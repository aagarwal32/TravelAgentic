import json
import os
import re
import unittest
from types import SimpleNamespace
from unittest.mock import patch

# The intake looks cities up in the database (db.database needs these settings); every
# test points it at an in-memory database of hand-made places instead.
os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("DATABASE_URL", "sqlite://")

import anthropic
import httpx
from langgraph.types import Command
from pydantic import ValidationError
from sqlalchemy.orm import sessionmaker
from location_fixtures import (DALLAS_FORT_WORTH_MARKET, GREENVILLE_SC_MARKET, ST_LOUIS_MARKET,
                               airport_rows, location_engine)
from services.agent import llm
from services.agent.graph import build_graph, parse_line, start_state
from services.agent.nodes.clarify import (COULD_NOT_UNDERSTAND, ERROR_TEXT, NIGHTS_FOR_HOTELS, PLACE_NOT_FOUND, QUESTIONS,
                                          build_card, merge_answers)
from services.agent.nodes.extract import parse_json_object
from services.agent.prompts import EXTRACT_PROMPT
from services.agent.state import AMENITY_TAGS, OPTIONAL, REQUIRED, TripConstraints, compute_missing
from services.location_service import LocationDataMissing

COMPLETE = dict(origin='Chicago', destination='New York', mode='fly',
                trip_type='round_trip', depart_date='2099-01-01',
                return_date='2099-01-05', budget=300, travelers=2)
# The same round trip with a departure window instead of exact dates, and no trip length
FLEXIBLE = {**{k: v for k, v in COMPLETE.items() if k not in ('depart_date', 'return_date')},
            'flexible_start': '2099-03-01', 'flexible_end': '2099-03-31'}


def choices(card: dict) -> list[dict]:
    """A place card's options without their coordinates (checked on their own), for comparing."""
    options = card['card']['options']
    assert all(isinstance(o['latitude'], float) and isinstance(o['longitude'], float) for o in options)
    return [{'value': o['value'], 'label': o['label']} for o in options]


def date_missing(c: TripConstraints) -> list[str]:
    """compute_missing without the place cards: these tests build TripConstraints
    directly, without the lookup that fills origin_place/destination_place."""
    return [f for f in compute_missing(c) if f not in ('origin_place', 'destination_place')]


class TripLoopTests(unittest.TestCase):
    def setUp(self):
        # AI replies and local data are fixtures; mock the Duffel search boundary.
        patcher = patch('services.agent.nodes.extract.generate')
        self.ai = patcher.start()
        self.addCleanup(patcher.stop)
        # ...and the hotel card's AI area tag: none, unless a test sets one
        suggest = patch('services.agent.nodes.extract.suggest_area', return_value=None)
        self.suggest = suggest.start()
        self.addCleanup(suggest.stop)
        flights = patch('services.agent.nodes.flight_search._search_offers', return_value=[])
        self.flights = flights.start()
        self.addCleanup(flights.stop)
        # ...and the LiteAPI hotel search boundary: no hotels found
        hotels = patch('services.agent.nodes.hotel_search.search_hotels_with_prices',
                       return_value={'hotels': [], 'priced': 0, 'cheapest': None, 'radius_km': 10.0,
                                     'unmet_hard': []})
        self.hotels = hotels.start()
        self.addCleanup(hotels.stop)
        # ...and the LiteAPI place lookup for a hotel_area: not found (city-center search)
        area = patch('services.agent.nodes.hotel_search.find_area',
                     return_value={'status': 'not_found', 'name': None, 'latitude': None, 'longitude': None,
                                   'km_from_center': None})
        area.start()
        self.addCleanup(area.stop)
        self.engine = location_engine()
        self.addCleanup(self.engine.dispose)
        sessions = sessionmaker(bind=self.engine)
        # The fixture trips are in 2099, far past the airlines' sales window on the real clock
        horizon = patch('services.agent.nodes.flight_search.SALES_HORIZON_DAYS', None)
        horizon.start()
        self.addCleanup(horizon.stop)
        for node in ('extract', 'flight_trends', 'flight_search'):
            database = patch(f'services.agent.nodes.{node}.SessionLocal', sessions)
            database.start()
            self.addCleanup(database.stop)
        # Keep planning independent of local datasets as well as the application database.
        markets = patch('services.agent.nodes.flight_trends.read_verified_airport_markets',
                        return_value={a.iata: a.dot_market_id for a in airport_rows()
                                      if a.dot_market_id is not None})
        markets.start()
        self.addCleanup(markets.stop)
        self.graph = build_graph()
        self.config = {'configurable': {'thread_id': self.id()}}

    def start(self, first_patch):
        self.ai.side_effect = [json.dumps(first_patch)]
        return self._pause(self.graph.invoke(start_state('my trip', 'mock'), self.config))

    def answer(self, resume, ai_patch=None):
        self.ai.side_effect = None if ai_patch is None else [json.dumps(ai_patch)]
        return self._pause(self.graph.invoke(Command(resume=resume), self.config))

    def _pause(self, result):
        return result['__interrupt__'][0].value if result.get('__interrupt__') else None

    def constraints(self):
        return self.graph.get_state(self.config).values['constraints']

    def new_thread(self, tag):
        """Start another conversation (its own checkpoint) in the same test, e.g. per subTest."""
        self.config = {'configurable': {'thread_id': f'{self.id()}-{tag}'}}

    def test_fixed_answer_saved_without_ai(self):
        card = self.start({k: v for k, v in COMPLETE.items() if k != 'budget'})
        self.assertEqual(card['card']['field'], 'budget')
        self.ai.reset_mock()
        self.answer({'value': 450})
        self.ai.assert_not_called()
        self.assertEqual(self.constraints()['budget'], 450)

    def test_travelers_default_to_one_and_are_not_asked(self):
        stack = self.start({k: v for k, v in COMPLETE.items() if k != 'travelers'})
        self.assertEqual(stack['type'], 'optional_cards')
        self.assertEqual(self.constraints()['travelers'], 1)

    def test_travelers_from_the_request_replace_the_default(self):
        self.start({k: v for k, v in COMPLETE.items() if k != 'travelers'})
        self.assertEqual(self.constraints()['travelers'], 1)
        self.new_thread('said')
        self.start({**COMPLETE, 'travelers': 4})
        self.assertEqual(self.constraints()['travelers'], 4)

    def test_typed_answer_calls_ai_once(self):
        card = self.start({'destination': 'Denver'})
        self.assertEqual(card['card']['field'], 'origin')
        self.ai.reset_mock()
        self.answer({'text': "O'Hare"}, ai_patch={'origin': 'Chicago'})
        self.assertEqual(self.ai.call_count, 1)
        sent = json.loads(self.ai.call_args.args[2])
        self.assertEqual(sent['answers'], [{'field': 'origin', 'question': 'Where are you leaving from?',
                                            'text': "O'Hare"}])
        self.assertIs(self.ai.call_args.args[1], EXTRACT_PROMPT)
        self.assertEqual(self.constraints()['origin'], 'Chicago')

    def test_one_typed_answer_can_fill_several_fields(self):
        self.start({'destination': 'Denver'})
        card = self.answer({'text': "flying out of O'Hare"}, ai_patch={'origin': 'Chicago', 'mode': 'fly'})
        self.assertEqual(self.constraints()['mode'], 'fly')
        self.assertEqual(card['card']['field'], 'trip_type')  # the mode card is skipped

    def test_invalid_fixed_answer_reshows_card_with_error(self):
        self.start({k: v for k, v in COMPLETE.items() if k != 'budget'})
        card = self.answer({'value': 0})
        self.assertEqual(card['card']['field'], 'budget')
        self.assertEqual(card['error'], ERROR_TEXT['budget'])
        self.assertEqual(self.constraints()['origin'], 'Chicago')
        self.assertEqual(self.constraints()['travelers'], 2)
        self.ai.assert_called_once()  # only the first request

    def test_unusable_typed_answer_reshows_card(self):
        self.start({k: v for k, v in COMPLETE.items() if k not in ('depart_date', 'return_date')})
        card = self.answer({'text': 'idk'}, ai_patch={})
        self.assertEqual(card['card']['field'], 'depart_date')
        self.assertEqual(card['error'], COULD_NOT_UNDERSTAND)
        card = self.answer({'value': '2099-01-01'})
        self.assertIsNone(card['error'])  # the old error is cleared

    def test_depart_range_sets_window_and_asks_for_nights(self):
        self.start({k: v for k, v in COMPLETE.items() if k not in ('depart_date', 'return_date')})
        self.ai.reset_mock()
        card = self.answer({'value': {'start': '2099-03-01', 'end': '2099-03-31'}})
        self.assertEqual(self.constraints()['flexible_start'], '2099-03-01')
        self.assertEqual(self.constraints()['flexible_end'], '2099-03-31')
        self.assertIsNone(self.constraints()['depart_date'])
        self.assertEqual(card['card']['field'], 'trip_nights')
        stack = self.answer({'value': 4})
        self.assertEqual(stack['type'], 'optional_cards')
        self.assertEqual(self.constraints()['trip_nights'], 4)
        self.assertIsNone(self.constraints()['return_date'])
        self.ai.assert_not_called()  # picker answers never need AI extraction

    def test_backwards_range_shows_range_error(self):
        self.start({k: v for k, v in COMPLETE.items() if k not in ('depart_date', 'return_date')})
        card = self.answer({'value': {'start': '2099-03-31', 'end': '2099-03-01'}})
        self.assertEqual(card['card']['field'], 'depart_date')
        self.assertEqual(card['error'], ERROR_TEXT['depart_date'])
        self.assertIn('end after the start', card['error'])

    def test_ai_null_does_not_erase_other_fields(self):
        self.start({k: v for k, v in COMPLETE.items() if k not in ('depart_date', 'return_date')})
        self.answer({'text': 'sometime in march'},
                    ai_patch={'flexible_start': '2099-03-01', 'flexible_end': '2099-03-31',
                              'origin': None, 'budget': None})
        self.assertEqual(self.constraints()['origin'], 'Chicago')
        self.assertEqual(self.constraints()['budget'], 300)
        self.assertEqual(self.constraints()['flexible_start'], '2099-03-01')

    def test_ai_null_does_not_erase_optional_answer(self):
        self.start({**COMPLETE, 'max_connections': 0})
        done = self.answer({'answers': {'activities': {'text': 'hiking'}}},
                           ai_patch={'activities': ['hiking'], 'max_connections': None})
        self.assertIsNone(done)
        self.assertEqual(self.constraints()['max_connections'], 0)  # never asked again, so must survive

    def test_ai_null_still_switches_exact_date_to_window(self):
        self.start({k: v for k, v in COMPLETE.items() if k not in ('origin', 'return_date')})
        self.assertEqual(self.constraints()['depart_date'], '2099-01-01')
        self.answer({'text': 'Chicago, and actually sometime in march'},
                    ai_patch={'origin': 'Chicago', 'depart_date': None, 'flexible_start': '2099-03-01',
                              'flexible_end': '2099-03-31'})
        self.assertIsNone(self.constraints()['depart_date'])
        self.assertEqual(self.constraints()['flexible_end'], '2099-03-31')

    # each card accepts only its own kind of answer

    def test_typed_text_on_picker_card_is_refused_without_ai(self):
        self.start({k: v for k, v in COMPLETE.items() if k != 'budget'})
        self.ai.reset_mock()
        card = self.answer({'text': 'about five hundred'})
        self.ai.assert_not_called()
        self.assertEqual(card['card']['field'], 'budget')
        self.assertEqual(card['error'], ERROR_TEXT['budget'])
        self.answer({'value': 500})  # the chat isn't stuck: a correct answer still works
        self.assertEqual(self.constraints()['budget'], 500)

    def test_value_on_text_card_is_refused(self):
        card = self.start({'destination': 'Denver'})
        self.assertEqual(card['card']['field'], 'origin')
        card = self.answer({'value': "O'Hare"})
        self.assertEqual(card['card']['field'], 'origin')
        self.assertEqual(card['error'], ERROR_TEXT['origin'])
        self.assertIsNone(self.constraints()['origin'])

    def test_depart_date_card_accepts_both_kinds(self):
        partial = {k: v for k, v in COMPLETE.items() if k not in ('depart_date', 'return_date')}
        self.start(partial)
        card = self.answer({'value': '2099-01-01'})
        self.assertEqual(card['card']['field'], 'return_date')
        self.new_thread('typed-window')
        self.start(partial)
        card = self.answer({'text': 'early january'},
                           ai_patch={'flexible_start': '2099-01-01', 'flexible_end': '2099-01-10'})
        self.assertEqual(card['card']['field'], 'trip_nights')  # a window asks for nights

    def test_wrong_kind_in_optional_stack_counts_as_skipped(self):
        self.start(COMPLETE)
        self.ai.reset_mock()
        done = self.answer({'answers': {'max_connections': {'text': 'nonstop please'}}})
        self.assertIsNone(done)
        self.ai.assert_not_called()
        self.assertIsNone(self.constraints()['max_connections'])
        self.assertIn('max_connections', self.graph.get_state(self.config).values['skipped'])

    # error text for typed answers

    def test_understood_but_invalid_typed_answer_shows_card_error(self):
        self.start({k: v for k, v in COMPLETE.items() if k not in ('depart_date', 'return_date')})
        card = self.answer({'text': 'last january'},
                           ai_patch={'flexible_start': '2020-01-01', 'flexible_end': '2020-01-31'})
        self.assertEqual(card['card']['field'], 'depart_date')
        self.assertEqual(card['error'], ERROR_TEXT['depart_date'])  # not "couldn't understand"

    def test_optional_stack_shown_once_and_skip_all_reaches_planning(self):
        stack = self.start(COMPLETE)
        self.assertEqual(stack['type'], 'optional_cards')
        fields = [c['field'] for c in stack['cards']]
        self.assertEqual(fields, ['max_connections', 'activities', 'hotel_preferences'])
        self.assertIsNone(self.answer({'answers': {}}))  # no second stack: the graph finished
        state = self.graph.get_state(self.config).values
        self.assertEqual(state['skipped'], fields)
        self.assertEqual(state['messages'][-1].content, 'Your trip details are ready for planning.')

    def test_mixed_optional_answers_make_one_ai_call(self):
        self.start(COMPLETE)
        self.ai.reset_mock()
        done = self.answer({'answers': {'max_connections': {'value': 0},
                                        'activities': {'text': 'museums and pizza'}}},
                           ai_patch={'activities': ['museums', 'food']})
        self.assertIsNone(done)
        self.assertEqual(self.ai.call_count, 1)
        self.assertEqual(self.constraints()['max_connections'], 0)
        self.assertEqual(self.constraints()['activities'], ['museums', 'food'])
        self.assertEqual(self.graph.get_state(self.config).values['skipped'], ['hotel_preferences'])

    def test_only_depart_date_and_place_cards_allow_text(self):
        card = self.start({k: v for k, v in COMPLETE.items() if k not in ('depart_date', 'return_date')})
        self.assertEqual(card['card']['input'], 'date_or_range')
        self.assertTrue(card['card']['allow_text'])
        typed_ok = ('depart_date', 'origin_place', 'destination_place')  # "I meant Greenville, Texas"
        pickers = [f for f, q in QUESTIONS.items() if q['input'] != 'text' and f not in typed_ok]
        self.assertTrue(pickers)
        for field in pickers:
            self.assertNotIn('allow_text', QUESTIONS[field], field)
        for field in typed_ok[1:]:
            self.assertTrue(QUESTIONS[field]['allow_text'], field)

    def test_driving_trip_has_no_layover_card(self):
        stack = self.start({**COMPLETE, 'mode': 'drive'})
        self.assertEqual([c['field'] for c in stack['cards']], ['activities', 'hotel_preferences'])

    def test_a_drive_asks_its_nights_not_one_way_or_round_trip(self):
        drive = {k: v for k, v in COMPLETE.items() if k not in ('trip_type', 'return_date')}
        drive['mode'] = 'drive'
        self.assertEqual(date_missing(TripConstraints(**drive)), ['trip_nights'])   # even with an exact departure
        self.assertEqual(date_missing(TripConstraints(**{**drive, 'trip_nights': 2})), [])
        self.assertEqual(date_missing(TripConstraints(**{**drive, 'return_date': '2099-01-05'})), [])   # a return given is enough
        no_mode = {k: v for k, v in drive.items() if k != 'mode'}
        self.assertEqual(date_missing(TripConstraints(**no_mode)), ['mode', 'trip_type'])   # asked once it's a flight
        # Card order: everything else, then the nights as a number box
        seen = []
        pause = self.start({'origin': 'Chicago', 'destination': 'Nashville'})
        answers = {'mode': {'value': 'drive'}, 'budget': {'value': 1000}, 'travelers': {'value': 1},
                   'depart_date': {'value': '2099-12-03'}, 'trip_nights': {'value': 2}}
        while pause and pause['type'] == 'required_question':
            seen.append(pause['card']['field'])
            if pause['card']['field'] == 'trip_nights':
                self.assertEqual(pause['card']['input'], 'number')
            pause = self.answer(answers[pause['card']['field']])
        self.assertEqual(seen, ['mode', 'budget', 'depart_date', 'trip_nights'])
        self.assertEqual(self.constraints()['trip_nights'], 2)
        self.assertIsNone(self.constraints()['trip_type'])
        # ...and no optional nights card on top
        self.assertNotIn('trip_nights', [c['field'] for c in pause['cards']])

    def test_no_rental_car_or_driver_age_card(self):
        self.assertNotIn('needs_car', QUESTIONS)
        self.assertNotIn('driver_age', QUESTIONS)
        seen = []
        pause = self.start({'origin': 'Chicago', 'destination': 'Nashville'})
        answers = {'mode': {'value': 'drive'}, 'budget': {'value': 800}, 'travelers': {'value': 4},
                   'depart_date': {'value': '2099-11-20'}, 'trip_nights': {'value': 3}}
        while pause:
            cards = [pause['card']] if pause['type'] == 'required_question' else pause['cards']
            seen += [c['field'] for c in cards]
            resume = (answers[pause['card']['field']] if pause['type'] == 'required_question'
                      else {'answers': {}})
            pause = self.answer(resume)
        self.assertNotIn('needs_car', seen)
        self.assertNotIn('driver_age', seen)
        self.assertEqual(self.constraints()['mode'], 'drive')

    def test_one_hotel_answer_saves_both_fields_in_one_call(self):
        self.start(COMPLETE)
        self.ai.reset_mock()
        reply = {'hotel_amenities': ['parking', 'wifi', 'pet friendly'],
                 'hotel_preferences': 'cheap, near downtown'}
        done = self.answer({'answers': {'hotel_preferences': {
            'text': 'cheap, free parking, needs wifi, near downtown, and my dog is coming'}}},
            ai_patch=reply)
        self.assertIsNone(done)
        self.ai.assert_called_once()
        for key, value in reply.items():
            self.assertEqual(self.constraints()[key], value)

    def test_amenity_tags_are_normalized_and_deduplicated(self):
        tags = [' WIFI ', 'wifi', 'PARKING', 'unknown', 'Pet Friendly', '']
        self.assertEqual(TripConstraints(hotel_amenities=tags).hotel_amenities,
                         ['wifi', 'parking', 'pet friendly'])

    def test_a_single_amenity_string_is_saved_as_a_list(self):
        self.assertEqual(TripConstraints(hotel_amenities=' WiFi ').hotel_amenities, ['wifi'])
        self.assertIsNone(TripConstraints(hotel_amenities='recording studio').hotel_amenities)

    def test_empty_and_invalid_amenity_lists_save_none(self):
        for tags in ([], ['unknown', '  '], [47, False]):
            with self.subTest(tags=tags):
                result = TripConstraints(hotel_amenities=tags).model_dump(mode='json')
                self.assertIsNone(result['hotel_amenities'])

    def test_amenities_only_answer_does_not_mark_hotel_card_skipped(self):
        self.start(COMPLETE)
        self.assertIsNone(self.answer({'answers': {'hotel_preferences': {'text': 'parking and wifi'}}},
                                      ai_patch={'hotel_amenities': ['parking', 'wifi']}))
        self.assertEqual(self.constraints()['hotel_amenities'], ['parking', 'wifi'])
        self.assertIsNone(self.constraints()['hotel_preferences'])
        self.assertNotIn('hotel_preferences', self.graph.get_state(self.config).values['skipped'])

    def test_hotel_area_is_trimmed_and_blank_means_none(self):
        self.assertEqual(TripConstraints(hotel_area='  Santa Monica Pier, Santa Monica, CA ').hotel_area,
                         'Santa Monica Pier, Santa Monica, CA')
        for blank in ('', '   ', None):
            with self.subTest(blank=blank):
                self.assertIsNone(TripConstraints(hotel_area=blank).hotel_area)

    def test_area_only_answer_is_saved_and_not_marked_skipped(self):
        self.start(COMPLETE)
        area = 'University of California, Los Angeles, Los Angeles, CA'
        self.assertIsNone(self.answer({'answers': {'hotel_preferences': {'text': 'close to UCLA'}}},
                                      ai_patch={'hotel_area': area}))
        self.assertEqual(self.constraints()['hotel_area'], area)
        self.assertIsNone(self.constraints()['hotel_preferences'])
        self.assertNotIn('hotel_preferences', self.graph.get_state(self.config).values['skipped'])

    def hotel_card(self, stack):
        return next(card for card in stack['cards'] if card['field'] == 'hotel_preferences')

    def test_area_in_first_request_fills_in_the_hotel_card(self):
        stack = self.start({**COMPLETE, 'hotel_area': 'Walt Disney World Resort, Orlando, FL'})
        card = self.hotel_card(stack)
        self.assertEqual(card['prefill'], {'tags': ['Near Walt Disney World Resort'], 'text': ''})
        self.suggest.assert_not_called()   # a place was already asked for: no AI suggestion

    def test_hotel_card_offers_common_tags_and_the_ai_area(self):
        self.suggest.return_value = 'Times Square'
        card = self.hotel_card(self.start(COMPLETE))
        self.assertEqual(card['tags'], ['Breakfast', 'Pool', 'Parking', 'WiFi', 'Gym', 'Near Times Square'])
        self.assertEqual(card['prefill'], {'tags': [], 'text': ''})
        self.suggest.assert_called_once()
        self.answer({'answers': {}})   # resuming doesn't ask the AI again
        self.suggest.assert_called_once()

    def test_editing_the_hotel_card_replaces_the_earlier_wishes(self):
        stack = self.start({**COMPLETE, 'hotel_amenities': ['wifi', 'pool'], 'hotel_area': 'Times Square, New York, NY'})
        self.assertEqual(self.hotel_card(stack)['prefill']['tags'], ['WiFi', 'Pool', 'Near Times Square'])
        # WiFi and the area tag removed, a wish typed: only what the answer says is kept
        self.answer({'answers': {'hotel_preferences': {'text': 'Pool, quiet room'}}},
                    ai_patch={'hotel_amenities': ['pool'], 'hotel_preferences': 'quiet room'})
        c = self.constraints()
        self.assertEqual((c['hotel_amenities'], c['hotel_area'], c['hotel_preferences']), (['pool'], None, 'quiet room'))

    def test_unsupported_hotel_wish_can_still_be_saved_as_text(self):
        self.start(COMPLETE)
        self.answer({'answers': {'hotel_preferences': {'text': 'near downtown, recording studio'}}},
                    ai_patch={'hotel_amenities': [], 'hotel_preferences': 'near downtown, recording studio'})
        self.assertIsNone(self.constraints()['hotel_amenities'])
        self.assertEqual(self.constraints()['hotel_preferences'], 'near downtown, recording studio')

    def test_amenities_have_no_separate_card(self):
        stack = self.start(COMPLETE)
        fields = [card['field'] for card in stack['cards']]
        self.assertNotIn('hotel_amenities', fields)
        self.assertNotIn('hotel_amenities', OPTIONAL)
        self.assertNotIn('hotel_amenities', QUESTIONS)
        self.assertIn('hotel_preferences', fields)

    def test_amenities_in_first_request_are_kept_when_the_card_is_left_as_is(self):
        stack = self.start({**COMPLETE, 'hotel_amenities': ['wifi']})
        card = self.hotel_card(stack)
        self.assertEqual(card['prefill'], {'tags': ['WiFi'], 'text': ''})
        self.assertNotIn('WiFi', card['tags'])   # already chosen, so not offered again
        self.assertIsNone(self.answer({'answers': {}}))   # left as it was: nothing sent
        self.assertEqual(self.constraints()['hotel_amenities'], ['wifi'])

    def test_prompt_lists_exactly_the_supported_amenity_tags(self):
        match = re.search(r'- hotel_amenities:[^\n]*:\n([^.]+)\.\n', EXTRACT_PROMPT)
        self.assertIsNotNone(match)
        self.assertEqual([tag.strip() for tag in match.group(1).split(',')], AMENITY_TAGS)

    def test_drift_guard(self):
        for field in TripConstraints.model_fields:
            self.assertIn(field, EXTRACT_PROMPT, field)
        for field in REQUIRED + ['depart_date', 'return_date', 'trip_nights']:
            self.assertIn(field, QUESTIONS, field)
            self.assertIn(field, ERROR_TEXT, field)

    def test_flexible_round_trip_asks_nights_when_both_are_missing(self):
        self.assertEqual(date_missing(TripConstraints(**FLEXIBLE)), ['trip_nights'])

    # AI responses below are mocked. These exercise Python validation and routing,
    # not whether a live model understands the user's wording.

    def test_window_with_nights_in_first_request_asks_no_return_or_nights_card(self):
        # the issue's example: "Chicago to Tampa in December, stay 2 nights" is one AI call, then the mode card
        # (Denver stands in for Tampa: the test location data has no Tampa)
        card = self.start({'origin': 'Chicago', 'destination': 'Denver', 'flexible_start': '2099-12-01',
                           'flexible_end': '2099-12-31', 'trip_nights': 2})
        self.assertEqual(card['card']['field'], 'mode')
        self.assertEqual(self.constraints()['trip_nights'], 2)
        self.assertIsNone(self.constraints()['return_date'])
        answers = {'mode': {'value': 'fly'}, 'trip_type': {'value': 'round_trip'},
                   'budget': {'value': 500}}
        seen = []
        while card['type'] == 'required_question':
            seen.append(card['card']['field'])
            card = self.answer(answers[card['card']['field']])
        self.assertEqual(card['type'], 'optional_cards')
        self.assertEqual(seen, ['mode', 'trip_type', 'budget'])  # no return or nights card (nor travelers)
        self.assertEqual(self.ai.call_count, 1)

    def test_flexible_round_trip_without_return_or_nights_asks_nights_card(self):
        self.assertEqual(self.start(FLEXIBLE), {
            'type': 'required_question',
            'card': {'field': 'trip_nights', 'text': 'How many nights do you want to stay?', 'input': 'number', 'min': 1, 'max': 30},
            'error': None})

    def test_window_nights_picker_answer_saved_without_ai(self):
        self.start(FLEXIBLE)
        self.ai.reset_mock()
        stack = self.answer({'value': 4})
        self.ai.assert_not_called()
        self.assertEqual(self.constraints()['trip_nights'], 4)
        self.assertIsNone(self.constraints()['return_date'])
        self.assertEqual(stack['type'], 'optional_cards')  # intake carries on as usual

    def test_exact_date_with_nights_fills_return_date_without_return_card(self):
        stack = self.start({**{k: v for k, v in COMPLETE.items() if k != 'return_date'}, 'trip_nights': 4})
        self.assertEqual(stack['type'], 'optional_cards')  # the return card is skipped
        self.assertEqual(self.constraints()['return_date'], '2099-01-05')
        self.assertEqual(self.constraints()['trip_nights'], 4)

    def test_exact_date_with_return_date_fills_nights(self):
        self.start(COMPLETE)  # 2099-01-01 to 2099-01-05
        self.assertEqual(self.constraints()['trip_nights'], 4)

    def test_conflicting_return_date_and_nights_keep_return_date(self):
        self.start({**COMPLETE, 'trip_nights': 2})
        self.assertEqual(self.constraints()['return_date'], '2099-01-05')
        self.assertEqual(self.constraints()['trip_nights'], 4)  # recalculated from the return date

    def test_new_nights_or_return_date_replaces_the_derived_one(self):
        self.start(COMPLETE)  # return 2099-01-05, so 4 nights
        self.answer({'answers': {'activities': {'text': 'hiking, and make it 6 nights'}}},
                    ai_patch={'activities': ['hiking'], 'trip_nights': 6})
        self.assertEqual(self.constraints()['trip_nights'], 6)
        self.assertEqual(self.constraints()['return_date'], '2099-01-07')  # derived again, not kept
        current = TripConstraints(**self.constraints())
        self.assertEqual(merge_answers(current, {'return_date': '2099-01-03'}).trip_nights, 2)

    def test_window_with_return_date_is_kept_without_nights_question(self):
        # The AI response is mocked: Python must save the window and exact return
        # and continue intake, not ask for nights or test the AI's understanding.
        stack = self.start({**FLEXIBLE, 'return_date': '2099-03-15'})
        self.assertEqual(self.constraints()['flexible_start'], '2099-03-01')
        self.assertEqual(self.constraints()['flexible_end'], '2099-03-31')
        self.assertEqual(self.constraints()['return_date'], '2099-03-15')
        self.assertIsNone(self.constraints()['trip_nights'])
        self.assertEqual(stack['type'], 'optional_cards')
        self.assertIsNone(self.answer({'answers': {}}))
        values = self.graph.get_state(self.config).values
        self.assertEqual(values['constraints']['return_date'], '2099-03-15')
        self.assertEqual(values['hotel_options']['checkout'], '2099-03-15')
        self.ai.assert_called_once()

    def test_saved_window_state_preserves_return_and_nights_on_load(self):
        saved = {**FLEXIBLE, 'return_date': '2099-04-02', 'trip_nights': 2}
        restored = TripConstraints(**saved)
        reloaded = TripConstraints(**restored.model_dump(mode='json'))
        self.assertEqual(reloaded.return_date.isoformat(), '2099-04-02')
        self.assertEqual(reloaded.trip_nights, 2)
        self.assertEqual(reloaded.flexible_start.isoformat(), '2099-03-01')
        self.assertEqual(reloaded.flexible_end.isoformat(), '2099-03-31')
        self.assertEqual(date_missing(reloaded), [])

    def test_invalid_nights_from_initial_extraction_keep_other_details(self):
        for bad in (0, 31):
            with self.subTest(nights=bad):
                self.new_thread(bad)
                self.ai.reset_mock()
                card = self.start({**FLEXIBLE, 'trip_nights': bad})
                self.assertEqual(card['card']['field'], 'trip_nights')
                self.assertIsNone(self.constraints()['trip_nights'])
                self.assertEqual(self.constraints()['origin'], COMPLETE['origin'])
                self.assertEqual(self.constraints()['budget'], COMPLETE['budget'])
                self.assertEqual(self.constraints()['flexible_start'], '2099-03-01')
                self.assertEqual(self.constraints()['flexible_end'], '2099-03-31')
                self.assertEqual(self.answer({'value': 3})['type'], 'optional_cards')
                self.ai.assert_called_once()  # only the initial request

    def test_return_date_outside_1_to_30_nights_is_kept_without_nights(self):
        # Exact round trips of any length were valid before trip_nights existed and still are
        for return_date, nights in (('2099-01-01', None), ('2099-02-01', None), ('2099-01-31', 30)):
            with self.subTest(return_date=return_date):
                self.new_thread(return_date)
                self.start({k: v for k, v in COMPLETE.items() if k != 'return_date'})
                stack = self.answer({'value': return_date})
                self.assertEqual(stack['type'], 'optional_cards')  # accepted, no return card again
                self.assertEqual(self.constraints()['return_date'], return_date)
                self.assertEqual(self.constraints()['trip_nights'], nights)
        self.new_thread('first-request')
        stack = self.start({**COMPLETE, 'return_date': '2099-02-15'})  # 45 nights, typed in the first request
        self.assertEqual(stack['type'], 'optional_cards')
        self.assertEqual(self.constraints()['return_date'], '2099-02-15')
        self.assertIsNone(self.constraints()['trip_nights'])
        legacy = TripConstraints(**{**COMPLETE, 'return_date': '2099-02-15'})  # a saved 45-night trip still loads
        self.assertEqual((legacy.return_date.isoformat(), legacy.trip_nights), ('2099-02-15', None))

    def test_return_before_departure_still_reshows_return_card(self):
        self.start({k: v for k, v in COMPLETE.items() if k != 'return_date'})
        card = self.answer({'value': '2098-12-31'})
        self.assertEqual(card['card']['field'], 'return_date')
        self.assertEqual(card['card']['min'], '2099-01-01')
        self.assertEqual(card['error'], ERROR_TEXT['return_date'])

    def test_ai_return_date_with_a_window_keeps_saved_nights(self):
        self.start({**FLEXIBLE, 'trip_nights': 3})
        done = self.answer({'answers': {'activities': {'text': 'hiking, back by the 20th'}}},
                           ai_patch={'activities': ['hiking'], 'return_date': '2099-03-20'})
        self.assertIsNone(done)  # the nights card is not asked again
        self.assertEqual(self.constraints()['return_date'], '2099-03-20')
        self.assertEqual(self.constraints()['trip_nights'], 3)

    def test_switching_exact_date_to_window_keeps_nights_and_drops_return(self):
        self.start({k: v for k, v in COMPLETE.items() if k != 'origin'})  # return 2099-01-05, so 4 nights
        stack = self.answer({'text': 'Chicago, and actually sometime in march'},
                            ai_patch={'origin': 'Chicago', 'depart_date': None, 'return_date': None,
                                      'flexible_start': '2099-03-01', 'flexible_end': '2099-03-31'})
        self.assertEqual(stack['type'], 'optional_cards')  # the 4 nights carry over, so no nights card
        self.assertEqual(self.constraints()['trip_nights'], 4)
        self.assertIsNone(self.constraints()['return_date'])

    def test_switching_window_to_exact_date_derives_return_from_saved_nights(self):
        self.start({**FLEXIBLE, 'trip_nights': 3})
        done = self.answer({'answers': {'hotel_preferences': {'text': 'cheap; and I will leave March 5'}}},
                           ai_patch={'hotel_preferences': 'cheap', 'depart_date': '2099-03-05',
                                     'flexible_start': None, 'flexible_end': None})
        self.assertIsNone(done)
        self.assertEqual(self.constraints()['depart_date'], '2099-03-05')
        self.assertEqual(self.constraints()['return_date'], '2099-03-08')
        self.assertEqual(self.constraints()['trip_nights'], 3)

    def test_one_way_trip_asks_no_nights_or_return(self):
        exact = {**{k: v for k, v in COMPLETE.items() if k != 'return_date'}, 'trip_type': 'one_way'}
        window = {**FLEXIBLE, 'trip_type': 'one_way'}
        for tag, trip in (('exact', exact), ('window', window)):
            with self.subTest(departure=tag):
                self.new_thread(tag)
                self.assertEqual(date_missing(TripConstraints(**trip)), [])
                stack = self.start(trip)
                self.assertEqual(stack['type'], 'optional_cards')
                # Nights only as an optional card, so hotels can still be priced
                nights = [card for card in stack['cards'] if card['field'] == 'trip_nights']
                self.assertEqual(len(nights), 1)
                self.assertEqual(nights[0]['input'], 'number')

    def test_one_way_nights_answer_lets_hotels_price_the_stay(self):
        trip = {**{k: v for k, v in COMPLETE.items() if k != 'return_date'}, 'trip_type': 'one_way'}
        self.start(trip)
        self.answer({'answers': {'trip_nights': {'value': 3}}})
        self.assertEqual(self.constraints()['trip_nights'], 3)

    def test_one_way_nights_card_is_not_offered_once_skipped_or_answered(self):
        trip = {**{k: v for k, v in COMPLETE.items() if k != 'return_date'}, 'trip_type': 'one_way', 'trip_nights': 2}
        stack = self.start(trip)
        fields = [card['field'] for card in stack['cards']] if stack and stack.get('type') == 'optional_cards' else []
        self.assertNotIn('trip_nights', fields)

    ONE_WAY = {**{k: v for k, v in COMPLETE.items() if k != 'return_date'}, 'trip_type': 'one_way'}

    def test_hotel_wishes_without_nights_ask_for_the_nights(self):
        self.start(self.ONE_WAY)
        again = self.answer({'answers': {'hotel_preferences': {'text': 'a quiet room'}}},
                            {'hotel_preferences': 'a quiet room'})
        # Asked again, filled in with the wishes, instead of skipping hotels silently
        self.assertEqual(again['type'], 'optional_cards')
        self.assertEqual(again['error'], NIGHTS_FOR_HOTELS)
        self.assertEqual([c['field'] for c in again['cards']], ['hotel_preferences', 'trip_nights'])
        self.assertEqual(again['cards'][0]['prefill']['text'], 'a quiet room')
        self.assertIsNone(self.answer({'answers': {'trip_nights': {'value': 3}}}))
        self.assertEqual(self.constraints()['trip_nights'], 3)
        self.hotels.assert_called_once()

    def test_prefilled_hotel_wishes_need_nights_until_the_card_is_cleared(self):
        stack = self.start({**self.ONE_WAY, 'hotel_preferences': 'a quiet room'})
        self.assertIn('trip_nights', [c['field'] for c in stack['cards']])
        again = self.answer({'answers': {}})   # skipping everything: the wishes still need nights
        self.assertEqual(again['error'], NIGHTS_FOR_HOTELS)
        # Cleared: no hotels wanted, so nights are optional again and the plan finishes
        self.assertIsNone(self.answer({'answers': {'hotel_preferences': {'text': ''}}}))
        self.assertIsNone(self.constraints()['hotel_preferences'])
        self.hotels.assert_not_called()

    def hotels_only(self):
        """Search hotels on the finished plan (POST /chats/{id}/plan/hotels)."""
        return self._pause(self.graph.invoke({'hotels_only': True, 'pending_answers': [], 'cards_error': None},
                                             self.config))

    def test_search_hotels_adds_hotels_without_searching_flights_again(self):
        self.start(self.ONE_WAY)
        self.assertIsNone(self.answer({'answers': {}}))   # no nights: hotels skipped
        before = self.graph.get_state(self.config).values
        self.assertEqual(before['hotel_options']['status'], 'skipped')
        self.flights.reset_mock()
        cards = self.hotels_only()
        self.assertEqual(cards['type'], 'hotel_cards')
        self.assertEqual([(c['field'], c.get('required')) for c in cards['cards']],
                         [('trip_nights', True), ('hotel_preferences', None), ('hotel_budget', None)])
        self.assertNotIn('prefill_value', cards['cards'][0])   # no nights yet: empty
        self.assertIsNone(self.answer({'answers': {'trip_nights': {'value': 3}}}))
        after = self.graph.get_state(self.config).values
        self.flights.assert_not_called()
        self.hotels.assert_called_once()
        self.assertEqual(after['flight_offers'], before['flight_offers'])
        self.assertEqual(after['hotel_options']['status'], 'empty')   # searched (the stand-in finds none)
        self.assertEqual(after['constraints']['trip_nights'], 3)
        self.assertFalse(after['hotels_only'])

    def test_search_hotels_asks_again_without_nights_and_can_be_cancelled(self):
        self.start(self.ONE_WAY)
        self.answer({'answers': {}})
        before = self.graph.get_state(self.config).values
        self.hotels_only()
        again = self.answer({'answers': {}})
        self.assertEqual((again['type'], again['error']), ('hotel_cards', NIGHTS_FOR_HOTELS))
        self.assertIsNone(self.answer({'cancel': True}))
        after = self.graph.get_state(self.config).values
        self.hotels.assert_not_called()
        self.assertEqual(after['hotel_options'], before['hotel_options'])
        self.assertEqual(after['constraints'], before['constraints'])
        self.assertFalse(after['hotels_only'])

    def test_search_hotels_again_asks_only_the_hotel_card_when_the_stay_is_known(self):
        self.start(COMPLETE)
        self.answer({'answers': {}})   # round trip: hotels searched, none found
        cards = self.hotels_only()
        # A round trip's stay follows its return flight: no nights card
        self.assertEqual([c['field'] for c in cards['cards']], ['hotel_preferences', 'hotel_budget'])
        self.assertIsNone(self.answer({'answers': {'hotel_preferences': {'text': 'pool'}}},
                                      {'hotel_amenities': ['pool']}))
        self.assertEqual(self.constraints()['hotel_amenities'], ['pool'])
        self.assertEqual(self.hotels.call_count, 2)

    def test_the_hotel_budget_card_starts_with_what_the_flight_leaves(self):
        self.start({**self.ONE_WAY, 'trip_nights': 2})
        self.answer({'answers': {}})
        cards = self.hotels_only()
        nights, budget = cards['cards'][0], cards['cards'][-1]
        # A one-way trip's nights can change without new flights: offered, filled in
        self.assertEqual((nights['field'], nights['required'], nights['prefill_value']), ('trip_nights', True, 2))
        self.assertEqual(budget['field'], 'hotel_budget')
        self.assertEqual(budget['prefill_value'], COMPLETE['budget'])   # the stand-in finds no flights
        self.assertIn('trip budget', budget['note'])

    def test_the_hotel_budget_is_prefilled_in_whole_dollars(self):
        # The number box takes no cents: $1,252.37 left is offered as 1252
        self.start({**self.ONE_WAY, 'trip_nights': 2, 'budget': 1252.37})
        self.answer({'answers': {}})
        budget = self.hotels_only()['cards'][-1]
        self.assertEqual(budget['prefill_value'], 1252)
        self.assertIsInstance(budget['prefill_value'], int)
        self.assertIn('$1,252 trip budget', budget['note'])

    def test_a_hotel_budget_of_your_own_is_used_and_kept_for_the_next_hotel_search(self):
        self.start({**self.ONE_WAY, 'trip_nights': 2})
        self.answer({'answers': {}})
        self.hotels_only()
        self.assertIsNone(self.answer({'answers': {'hotel_budget': {'value': 5000}}}))
        values = self.graph.get_state(self.config).values
        self.assertEqual(values['hotel_budget_set'], 5000)
        self.assertEqual((values['hotel_options']['hotel_budget'], values['hotel_options']['budget_set']), (5000, True))
        self.assertEqual(self.hotels.call_args.kwargs['max_total'], 5000)   # over the $300 trip budget: allowed
        again = self.hotels_only()['cards'][-1]
        self.assertEqual(again['prefill_value'], 5000)
        self.assertIn('last hotel search', again['note'])

    def test_answers_given_up_front_search_hotels_without_asking(self):
        self.start({**self.ONE_WAY, 'trip_nights': 2})
        self.answer({'answers': {}})
        self.flights.reset_mock()
        self.hotels.reset_mock()
        done = self._pause(self.graph.invoke({'hotels_only': True, 'pending_answers': [], 'cards_error': None,
                                              'hotel_answers': {'trip_nights': {'value': 4}}}, self.config))
        self.assertIsNone(done)
        values = self.graph.get_state(self.config).values
        self.assertEqual(values['constraints']['trip_nights'], 4)
        self.assertIsNone(values['hotel_answers'])
        self.flights.assert_not_called()
        self.hotels.assert_called_once()

    def test_wishes_up_front_on_a_trip_without_nights_open_the_cards(self):
        self.start(self.ONE_WAY)
        self.answer({'answers': {}})
        self.ai.side_effect = [json.dumps({'hotel_amenities': ['pool']})]
        cards = self._pause(self.graph.invoke({'hotels_only': True, 'pending_answers': [], 'cards_error': None,
                                               'hotel_answers': {'hotel_preferences': {'text': 'pool'}}}, self.config))
        self.assertEqual((cards['type'], cards['error']), ('hotel_cards', NIGHTS_FOR_HOTELS))

    DRIVE_WINDOW = {**{k: v for k, v in FLEXIBLE.items() if k != 'trip_type'}, 'mode': 'drive', 'trip_nights': 2}

    def test_a_drive_with_a_window_asks_for_one_departure_day(self):
        card = self.start(self.DRIVE_WINDOW)
        self.assertEqual(card['card']['field'], 'depart_date')
        self.assertTrue(card['card']['exact_only'])
        self.assertEqual(card['card']['hint'], 'A road trip needs one departure day. You said between Mar 1 and Mar 31.')
        self.answer({'value': '2099-03-10'})
        c = self.constraints()
        self.assertEqual((c['depart_date'], c['flexible_start'], c['flexible_end']), ('2099-03-10', None, None))

    def test_a_drive_answered_with_a_window_is_asked_again(self):
        self.start(self.DRIVE_WINDOW)
        again = self.answer({'value': {'start': '2099-03-01', 'end': '2099-03-05'}})
        self.assertEqual((again['card']['field'], again['error']), ('depart_date', ERROR_TEXT['depart_date_drive']))

    def test_a_flight_keeps_its_window(self):
        stack = self.start({**FLEXIBLE, 'trip_nights': 3})
        self.assertEqual(stack['type'], 'optional_cards')
        self.assertNotIn('exact_only', build_card('depart_date', TripConstraints(**FLEXIBLE)))

    def test_return_card_never_asks_latest_date_back(self):
        card = build_card('return_date', TripConstraints(**FLEXIBLE))
        self.assertEqual(card['text'], 'When do you want to come back?')
        self.assertEqual(card['min'], '2099-03-01')
        self.assertEqual(build_card('return_date', TripConstraints(**COMPLETE))['min'], '2099-01-01')
        self.assertNotIn('latest', json.dumps(QUESTIONS).lower())

    def test_prompt_extracts_nights_and_leaves_date_math_to_code(self):
        self.assertIn('"Chicago to Tampa in december, stay 2 nights"', EXTRACT_PROMPT)
        self.assertIn('"flexible_end": "2026-12-31", "trip_nights": 2}', EXTRACT_PROMPT)
        self.assertIn('"for a week" -> 7', EXTRACT_PROMPT)
        self.assertNotIn('depart_date + 4 days', EXTRACT_PROMPT)  # the AI no longer computes return dates
        # The month we're in means the rest of it, not next year's (Dec 1 -> Dec 2-31)
        self.assertIn('on 2026-12-01, "in December" is\n  2026-12-02 to 2026-12-31, not next December', EXTRACT_PROMPT)
        self.assertIn('"text": "sometime in october"}]\n{"flexible_start": "2026-10-15", "flexible_end": "2026-10-31"}', EXTRACT_PROMPT)
        # One-way trips keep their nights: hotels need a stay length
        self.assertIn('Keep it on a one-way trip too', EXTRACT_PROMPT)
        self.assertNotIn('Leave it out if they say one-way', EXTRACT_PROMPT)

    def test_invalid_window_nights_retry_without_ai_or_losing_details(self):
        self.start(FLEXIBLE)
        self.ai.reset_mock()
        for invalid in (0, 31, 'four'):
            with self.subTest(trip_nights=invalid):
                card = self.answer({'value': invalid})
                self.assertEqual(card['card']['field'], 'trip_nights')
                self.assertEqual(card['error'], ERROR_TEXT['trip_nights'])
                self.assertIsNone(self.constraints()['trip_nights'])
                self.assertEqual(self.constraints()['flexible_start'], '2099-03-01')
                self.assertEqual(self.constraints()['flexible_end'], '2099-03-31')
                self.assertEqual(self.constraints()['budget'], COMPLETE['budget'])
        stack = self.answer({'value': 4})
        self.assertEqual(stack['type'], 'optional_cards')
        self.assertEqual(self.constraints()['trip_nights'], 4)
        self.ai.assert_not_called()

    def test_supplied_nights_at_valid_limits_skip_return_question(self):
        for nights in (1, 30):
            with self.subTest(trip_nights=nights):
                self.new_thread(nights)
                stack = self.start({**FLEXIBLE, 'trip_nights': nights})
                self.assertEqual(stack['type'], 'optional_cards')
                self.assertEqual(self.constraints()['trip_nights'], nights)
                self.assertIsNone(self.constraints()['return_date'])

    def test_adding_nights_to_window_preserves_saved_return(self):
        self.start({**FLEXIBLE, 'return_date': '2099-03-15'})
        done = self.answer({'answers': {'activities': {'text': 'museums, and stay 2 nights'}}},
                           ai_patch={'activities': ['museums'], 'trip_nights': 2})
        self.assertIsNone(done)
        self.assertEqual(self.constraints()['return_date'], '2099-03-15')
        self.assertEqual(self.constraints()['trip_nights'], 2)
        self.assertEqual(self.constraints()['activities'], ['museums'])
        self.assertEqual(self.constraints()['flexible_start'], '2099-03-01')
        self.assertEqual(self.constraints()['flexible_end'], '2099-03-31')

    def test_editing_window_return_or_nights_preserves_the_other_constraint(self):
        cases = (({'trip_nights': 3}, '2099-03-15', 3),
                 ({'return_date': '2099-03-20'}, '2099-03-20', 2))
        for patch_values, expected_return, expected_nights in cases:
            with self.subTest(patch=patch_values):
                self.new_thread(expected_return + str(expected_nights))
                self.start({**FLEXIBLE, 'return_date': '2099-03-15', 'trip_nights': 2})
                done = self.answer({'answers': {'activities': {'text': 'hiking, and change my dates'}}},
                                   ai_patch={'activities': ['hiking'], **patch_values})
                self.assertIsNone(done)
                self.assertEqual(self.constraints()['return_date'], expected_return)
                self.assertEqual(self.constraints()['trip_nights'], expected_nights)
                self.assertEqual(self.constraints()['activities'], ['hiking'])

    def test_incompatible_nights_do_not_erase_other_answers(self):
        self.start({**FLEXIBLE, 'return_date': '2099-03-02'})
        done = self.answer({'answers': {'activities': {'text': 'museums and 2 nights'}}},
                           ai_patch={'activities': ['museums'], 'trip_nights': 2})
        self.assertIsNone(done)
        self.assertIsNone(self.constraints()['trip_nights'])  # would require a February departure
        self.assertEqual(self.constraints()['activities'], ['museums'])
        self.assertEqual(self.constraints()['return_date'], '2099-03-02')
        self.assertEqual(self.constraints()['flexible_start'], '2099-03-01')
        self.assertEqual(self.constraints()['flexible_end'], '2099-03-31')

    def test_incompatible_return_edit_preserves_saved_dates_and_valid_answers(self):
        self.start({**FLEXIBLE, 'return_date': '2099-03-15', 'trip_nights': 2})
        done = self.answer({'answers': {'hotel_preferences': {'text': 'quiet, back February 28'}}},
                           ai_patch={'hotel_preferences': 'quiet', 'return_date': '2099-02-28'})
        self.assertIsNone(done)
        self.assertEqual(self.constraints()['return_date'], '2099-03-15')
        self.assertEqual(self.constraints()['trip_nights'], 2)
        self.assertEqual(self.constraints()['hotel_preferences'], 'quiet')

    def test_return_by_request_reaches_extraction_and_preserves_its_result(self):
        # This verifies the prompt/input contract and Python's handling of the
        # mocked response, not a live model's interpretation of "return by".
        request = ('Round trip flying Chicago to New York sometime in December 2099, '
                   'return by December 15, 2099. Two travelers, $300 total.')
        extracted = {**FLEXIBLE, 'flexible_start': '2099-12-01',
                     'flexible_end': '2099-12-31', 'return_date': '2099-12-15'}
        self.ai.side_effect = [json.dumps(extracted)]
        stack = self._pause(self.graph.invoke(start_state(request, 'mock'), self.config))
        self.assertEqual(stack['type'], 'optional_cards')
        sent = json.loads(self.ai.call_args.args[2])
        self.assertEqual(sent['answers'], [{'field': None, 'question': None, 'text': request}])
        self.assertIs(self.ai.call_args.args[1], EXTRACT_PROMPT)
        self.assertEqual(self.constraints()['return_date'], '2099-12-15')
        self.assertEqual(self.constraints()['flexible_end'], '2099-12-31')
        self.assertIsNone(self.constraints()['depart_date'])
        self.assertIsNone(self.constraints()['trip_nights'])
        self.ai.assert_called_once()

    def test_switching_to_window_can_preserve_an_explicit_return(self):
        self.start({k: v for k, v in COMPLETE.items() if k != 'origin'})
        # The user restates the return, so the AI patch carries it with the window
        stack = self.answer({'text': 'Chicago, leaving sometime in January, back January 5'},
                            ai_patch={'origin': 'Chicago', 'depart_date': None, 'return_date': '2099-01-05',
                                      'flexible_start': '2099-01-01', 'flexible_end': '2099-01-31'})
        self.assertEqual(stack['type'], 'optional_cards')
        self.assertEqual(self.constraints()['return_date'], '2099-01-05')
        self.assertEqual(self.constraints()['trip_nights'], 4)
        self.assertIsNone(self.constraints()['depart_date'])

    def test_switching_to_window_drops_the_derived_return_and_keeps_nights(self):
        # Exact Jan 1 + 4 nights derives a Jan 5 return; "anytime in January" must not
        # keep it, or return minus nights would pin the window to the old Jan 1 departure
        trip = {k: v for k, v in COMPLETE.items() if k not in ('origin', 'return_date')}
        self.start({**trip, 'trip_nights': 4})
        self.assertEqual(self.constraints()['return_date'], '2099-01-05')
        stack = self.answer({'text': 'Chicago, leaving anytime in January'},
                            ai_patch={'origin': 'Chicago', 'depart_date': None,
                                      'flexible_start': '2099-01-01', 'flexible_end': '2099-01-31'})
        self.assertEqual(stack['type'], 'optional_cards')  # nights are known, so no card
        self.assertIsNone(self.constraints()['depart_date'])
        self.assertIsNone(self.constraints()['return_date'])
        self.assertEqual(self.constraints()['trip_nights'], 4)
        self.assertEqual(self.constraints()['flexible_end'], '2099-01-31')

    # Places: origin and destination are resolved once during intake

    def test_unique_city_is_saved_without_a_card(self):
        stack = self.start({**COMPLETE, 'origin': 'Chicago', 'destination': 'Fort Worth'})
        self.assertEqual(stack['type'], 'optional_cards')  # no place card was needed
        place = self.constraints()['destination_place']
        self.assertEqual(place['id'], 'us-tx-fort-worth')
        self.assertEqual((place['city'], place['state']), ('Fort Worth', 'TX'))
        self.assertEqual(place['airports'], ['FTW', 'DFW', 'DAL'])
        self.assertEqual(place['dot_market_id'], DALLAS_FORT_WORTH_MARKET)
        self.assertEqual(place['flight_airports'], ['DFW', 'DAL'])
        self.assertEqual(set(place), {
            'id', 'city', 'state', 'latitude', 'longitude', 'airports', 'dot_market_id', 'flight_airports',
        })
        self.assertEqual(self.constraints()['origin_place']['id'], 'us-il-chicago')
        self.assertEqual(self.constraints()['destination'], 'Fort Worth')  # the typed text is kept

    def test_state_given_with_the_city_resolves_directly(self):
        self.start({**COMPLETE, 'destination': 'Greenville, SC'})
        self.assertEqual(self.constraints()['destination_place']['id'], 'us-sc-greenville')

    def test_ambiguous_city_asks_which_one(self):
        card = self.start({**COMPLETE, 'destination': 'Greenville'})
        self.assertEqual(card['type'], 'required_question')
        self.assertIsNone(card['error'])
        self.assertEqual(card['card']['field'], 'destination_place')
        self.assertEqual(card['card']['text'], 'Which Greenville do you mean?')
        self.assertEqual(card['card']['input'], 'choice')
        self.assertTrue(card['card']['allow_text'])
        self.assertEqual(choices(card), [  # biggest first, at most five
            {'value': 'us-nc-greenville', 'label': 'Greenville, NC'},
            {'value': 'us-sc-greenville', 'label': 'Greenville, SC'},
            {'value': 'us-tx-greenville', 'label': 'Greenville, TX'},
            {'value': 'us-ms-greenville', 'label': 'Greenville, MS'},
            {'value': 'us-wi-greenville', 'label': 'Greenville, WI'}])
        self.assertIsNone(self.constraints()['destination_place'])

    def test_much_bigger_match_still_asks(self):
        # Several matches always ask, as issue #21 says, even when one is far bigger:
        # Charlotte, NC (904k) vs Charlotte, MI (9k), St. Louis, MO (289k) vs MI (7k)
        card = self.start({**COMPLETE, 'origin': 'Charlotte', 'destination': 'Saint Louis'})
        self.assertEqual(card['card']['field'], 'origin_place')
        self.assertEqual(choices(card), [{'value': 'us-nc-charlotte', 'label': 'Charlotte, NC'},
                                                   {'value': 'us-mi-charlotte', 'label': 'Charlotte, MI'}])
        card = self.answer({'value': 'us-nc-charlotte'})
        self.assertEqual(card['card']['text'], 'Which St. Louis do you mean?')
        self.assertEqual([o['value'] for o in card['card']['options']], ['us-mo-saint-louis', 'us-mi-saint-louis'])
        self.answer({'value': 'us-mo-saint-louis'})
        self.assertEqual(self.constraints()['origin_place']['id'], 'us-nc-charlotte')
        self.assertEqual(self.constraints()['destination_place']['dot_market_id'], ST_LOUIS_MARKET)

    def test_atlantis_is_a_real_town(self):
        stack = self.start({**COMPLETE, 'destination': 'Atlantis'})
        self.assertEqual(stack['type'], 'optional_cards')  # one match: saved, no error
        self.assertEqual(self.constraints()['destination_place']['id'], 'us-fl-atlantis')

    def test_picking_a_place_saves_it_without_ai(self):
        self.start({**COMPLETE, 'destination': 'Greenville'})
        self.ai.reset_mock()
        stack = self.answer({'value': 'us-sc-greenville'})
        self.ai.assert_not_called()
        self.assertEqual(stack['type'], 'optional_cards')
        place = self.constraints()['destination_place']
        self.assertEqual((place['id'], place['airports'], place['dot_market_id']),
                         ('us-sc-greenville', ['GSP'], GREENVILLE_SC_MARKET))
        self.assertEqual(self.constraints()['destination'], 'Greenville')
        self.assertNotIn('destination_place', self.graph.get_state(self.config).values['place_choices'])

    def test_same_state_choices_are_distinct_and_save_the_selected_entity(self):
        card = self.start({**COMPLETE, 'destination': 'Greenville, NY'})
        self.assertEqual(card['card']['text'], 'Which Greenville do you mean?')
        self.assertEqual(choices(card), [
            {'value': 'us-ny-greenville-3630642', 'label': 'Greenville (CDP; Westchester County), NY'},
            {'value': 'us-ny-greenville-3630609', 'label': 'Greenville (CDP; Greene County), NY'}])
        self.ai.reset_mock()
        rejected = self.answer({'value': 'us-ny-greenville'})
        self.assertEqual(rejected['error'], ERROR_TEXT['destination_place'])
        self.answer({'value': 'us-ny-greenville-3630609'})
        self.ai.assert_not_called()
        place = self.constraints()['destination_place']
        self.assertEqual((place['id'], place['latitude'], place['airports'], place['dot_market_id']),
                         ('us-ny-greenville-3630609', 42.413789, [], None))

    def test_same_state_origin_card_distinguishes_city_and_village(self):
        card = self.start({**COMPLETE, 'origin': 'Waukesha, WI'})
        self.assertEqual(card['card']['field'], 'origin_place')
        self.assertEqual(card['card']['text'], 'Which Waukesha do you mean?')
        self.assertEqual([o['label'] for o in card['card']['options']],
                         ['Waukesha (city; Waukesha County), WI', 'Waukesha (village; Waukesha County), WI'])
        self.ai.reset_mock()
        self.answer({'value': 'us-wi-waukesha-5584275'})
        self.ai.assert_not_called()
        self.assertEqual(self.constraints()['origin_place']['latitude'], 42.960422)

    def test_typed_qualified_city_replaces_the_previous_same_name_place(self):
        self.start({**COMPLETE, 'destination': 'Greenville, NY'})
        self.answer({'value': 'us-ny-greenville-3630609'})
        self.answer({'answers': {'activities': {'text': 'actually the Westchester one'}}},
                    ai_patch={'destination': 'Greenville (CDP; Westchester County), NY'})
        self.assertEqual(self.constraints()['destination_place']['id'], 'us-ny-greenville-3630642')
        self.assertEqual(self.constraints()['destination_place']['dot_market_id'], 31703)

    def test_place_id_not_on_the_card_is_rejected(self):
        self.start({**COMPLETE, 'destination': 'Greenville'})
        self.ai.reset_mock()
        # A real place, but not one of this card's options (the 6th Greenville, then Chicago)
        for value in ('us-oh-greenville', 'us-il-chicago', {'id': 'us-sc-greenville'}):
            with self.subTest(value=value):
                card = self.answer({'value': value})
                self.assertEqual(card['card']['field'], 'destination_place')
                self.assertEqual(card['error'], ERROR_TEXT['destination_place'])
                self.assertEqual(len(card['card']['options']), 5)
                self.assertIsNone(self.constraints()['destination_place'])
        self.ai.assert_not_called()

    def test_typing_another_city_on_the_place_card(self):
        self.start({**COMPLETE, 'destination': 'Greenville'})
        self.ai.reset_mock()
        stack = self.answer({'text': 'oh, I meant Greenville, Texas'}, ai_patch={'destination': 'Greenville, TX'})
        self.assertEqual(self.ai.call_count, 1)
        sent = json.loads(self.ai.call_args.args[2])
        self.assertEqual(sent['answers'][0]['field'], 'destination_place')
        self.assertEqual(sent['answers'][0]['question'], 'Which Greenville do you mean?')
        self.assertEqual(stack['type'], 'optional_cards')
        self.assertEqual(self.constraints()['destination_place']['id'], 'us-tx-greenville')
        self.assertEqual(self.constraints()['destination'], 'Greenville, TX')

    def test_typed_city_that_is_still_ambiguous_gets_the_card_error(self):
        self.start({**COMPLETE, 'destination': 'Greenville'})
        card = self.answer({'text': 'Portland actually'}, ai_patch={'destination': 'Portland'})
        self.assertEqual(card['card']['text'], 'Which Portland do you mean?')
        self.assertEqual([o['label'] for o in card['card']['options']], ['Portland, OR', 'Portland, ME'])
        self.assertEqual(card['error'], ERROR_TEXT['destination_place'])
        card = self.answer({'text': 'hmm'}, ai_patch={})
        self.assertEqual(card['card']['text'], 'Which Portland do you mean?')
        self.assertEqual(card['error'], COULD_NOT_UNDERSTAND)

    def test_unknown_city_shows_the_city_card_with_the_us_only_error(self):
        card = self.start({**COMPLETE, 'destination': 'Narnia'})
        self.assertEqual(card['card']['field'], 'destination')
        self.assertEqual(card['card']['input'], 'text')
        self.assertEqual(card['error'], PLACE_NOT_FOUND)
        self.assertIn('in the US', card['error'])
        self.assertIn('"Greenville, SC"', card['error'])
        self.assertIsNone(self.constraints()['destination'])
        card = self.answer({'text': 'Denver'}, ai_patch={'destination': 'Denver'})
        self.assertEqual(card['type'], 'optional_cards')
        self.assertEqual(self.constraints()['destination_place']['id'], 'us-co-denver')

    def test_unknown_city_is_asked_before_other_missing_fields(self):
        card = self.start({'destination': 'Narnia'})  # origin not given yet
        self.assertEqual(card['card']['field'], 'destination')
        self.assertEqual(card['error'], PLACE_NOT_FOUND)
        card = self.answer({'text': 'Denver'}, ai_patch={'destination': 'Denver'})
        self.assertEqual(card['card']['field'], 'origin')
        self.assertIsNone(card['error'])

    # A typed answer can change the city (here on the activities text card; picker cards
    # such as travelers only take a value, so they never reach the AI)

    def test_changing_the_city_clears_the_old_place(self):
        self.start({**COMPLETE, 'destination': 'Denver'})
        self.assertEqual(self.constraints()['destination_place']['id'], 'us-co-denver')
        # "hiking, and make it Greenville": the new city is ambiguous, so Denver's place must go
        card = self.answer({'answers': {'activities': {'text': 'hiking, in Greenville instead'}}},
                           ai_patch={'activities': ['hiking'], 'destination': 'Greenville'})
        self.assertIsNone(self.constraints()['destination_place'])
        self.assertEqual(card['card']['field'], 'destination_place')
        self.answer({'value': 'us-sc-greenville'})
        self.assertEqual(self.constraints()['destination_place']['id'], 'us-sc-greenville')

    def test_changing_to_a_unique_city_replaces_the_place(self):
        self.start({**COMPLETE, 'destination': 'Denver'})
        self.answer({'answers': {'activities': {'text': 'hiking, going to Fort Worth'}}},
                    ai_patch={'activities': ['hiking'], 'destination': 'Fort Worth'})
        self.assertEqual(self.constraints()['destination_place']['id'], 'us-tx-fort-worth')
        self.assertEqual(self.constraints()['destination_place']['airports'], ['FTW', 'DFW', 'DAL'])

    def test_same_city_written_differently_keeps_the_picked_place(self):
        self.start({**COMPLETE, 'destination': 'Greenville'})
        self.answer({'value': 'us-sc-greenville'})
        self.answer({'answers': {'activities': {'text': 'hiking in greenville'}}},
                    ai_patch={'activities': ['hiking'], 'destination': 'greenville'})
        self.assertEqual(self.ai.call_count, 2)  # the typed answer did reach the AI
        self.assertEqual(self.constraints()['destination_place']['id'], 'us-sc-greenville')

    def test_ai_cannot_set_place_fields(self):
        fake = {'id': 'us-xx-fake', 'city': 'Fake', 'state': 'XX', 'latitude': 0, 'longitude': 0,
                'airports': ['XXX'], 'dot_market_id': 1}
        self.start({**COMPLETE, 'destination': 'Denver', 'destination_place': fake, 'origin_place': fake})
        self.assertEqual(self.constraints()['destination_place']['id'], 'us-co-denver')
        self.assertEqual(self.constraints()['origin_place']['id'], 'us-il-chicago')
        # The AI never sees the place fields: not in the schema, not in the constraints
        self.answer({'answers': {'activities': {'text': 'hiking'}}},
                    ai_patch={'activities': ['hiking'], 'destination_place': fake})
        sent = json.loads(self.ai.call_args.args[2])
        for field in ('origin_place', 'destination_place'):
            self.assertNotIn(field, sent['schema']['properties'])
            self.assertNotIn(field, sent['constraints'])
        self.assertNotIn('$defs', sent['schema'])
        self.assertEqual(self.constraints()['destination_place']['id'], 'us-co-denver')

    def test_origin_place_card_comes_right_after_the_origin(self):
        card = self.start({**COMPLETE, 'origin': 'Greenville', 'destination': 'Portland'})
        self.assertEqual(card['card']['field'], 'origin_place')
        card = self.answer({'value': 'us-nc-greenville'})
        self.assertEqual(card['card']['field'], 'destination_place')
        self.assertEqual(card['card']['text'], 'Which Portland do you mean?')
        self.assertIsNone(card['error'])
        self.answer({'value': 'us-me-portland'})
        self.assertEqual(self.constraints()['origin_place']['id'], 'us-nc-greenville')
        self.assertEqual(self.constraints()['destination_place']['id'], 'us-me-portland')

    def test_missing_place_comes_right_after_its_city(self):
        missing = compute_missing(TripConstraints(origin='Greenville', destination='Portland'))
        self.assertEqual(missing[:3], ['origin_place', 'destination_place', 'mode'])
        missing = compute_missing(TripConstraints(destination='Portland'))
        self.assertEqual(missing[:3], ['origin', 'destination_place', 'mode'])

    def test_driving_trip_keeps_a_place_without_airports(self):
        stack = self.start({**COMPLETE, 'mode': 'drive', 'destination': 'Jordan, MT'})
        self.assertEqual([c['field'] for c in stack['cards']], ['activities', 'hotel_preferences'])
        place = self.constraints()['destination_place']
        self.assertEqual((place['id'], place['airports'], place['dot_market_id']), ('us-mt-jordan', [], None))
        self.assertIsNone(self.answer({'answers': {}}))  # intake still finishes

    # Planning nodes after intake; no historical fare table and Duffel is mocked.

    def test_flying_trip_runs_all_planning_nodes(self):
        with patch('db.database.engine.connect',
                   side_effect=AssertionError('Trip tests must use the fixture database')):
            self.start(COMPLETE)
            self.assertIsNone(self.answer({'answers': {}}))
        values = self.graph.get_state(self.config).values
        for key in ('flight_trends', 'flight_offers', 'hotel_options'):
            self.assertEqual(values[key]['status'], 'empty', key)
        self.assertGreater(self.flights.call_count, 0)
        self.assertEqual(values['hotel_options']['checkin'], COMPLETE['depart_date'])
        self.assertEqual(values['messages'][-1].content, 'Your trip details are ready for planning.')

    def test_streaming_a_flying_trip_sends_map_events_in_order(self):
        self.start(COMPLETE)
        def hotels(center, *args, on_progress=None, **kwargs):
            for radius in (10.0, 20.0):
                on_progress({'radius_km': radius, 'status': 'searching'})
                on_progress({'radius_km': radius, 'status': 'done', 'listed': 0, 'priced': 0, 'fit': 0})
            return {'hotels': [], 'priced': 0, 'cheapest': None, 'radius_km': 20.0, 'unmet_hard': []}
        self.hotels.side_effect = hotels
        with patch('db.database.engine.connect',
                   side_effect=AssertionError('Trip tests must use the fixture database')):
            chunks = list(self.graph.stream(Command(resume={'answers': {}}), self.config,
                                            stream_mode=['custom', 'updates']))
        events = [chunk for mode, chunk in chunks if mode == 'custom']
        json.dumps(events, allow_nan=False)
        # Every event names its node, and the nodes report in graph order
        nodes = [e['node'] for e in events]
        self.assertEqual(list(dict.fromkeys(nodes)), ['flight_trends', 'flight_search', 'hotel_search'])
        stages = [(e['node'], e['status']) for e in events if e['type'] == 'stage']
        self.assertEqual(stages, [('flight_trends', 'started'), ('flight_search', 'started'), ('hotel_search', 'started')])
        # Each search starts before it ends, with one ending per start
        searches = [e for e in events if e['type'] == 'flight_search']
        self.assertGreater(len(searches), 0)
        for started in (e for e in searches if e['status'] == 'started'):
            ends = [e for e in searches if e['id'] == started['id'] and e['status'] != 'started']
            self.assertEqual(len(ends), 1)
            self.assertLess(searches.index(started), searches.index(ends[0]))
        self.assertEqual([(e['radius_km'], e['status']) for e in events if e['type'] == 'hotel_ring'],
                         [(10.0, 'searching'), (10.0, 'done'), (20.0, 'searching'), (20.0, 'done')])
        center = next(e for e in events if e['type'] == 'hotel_center')
        self.assertEqual(center['source'], 'city')
        # The same run without streaming (invoke) is unchanged: the results are the source of truth
        self.assertEqual(self.graph.get_state(self.config).values['hotel_options']['status'], 'empty')

    def test_driving_trip_skips_the_flight_nodes(self):
        self.start({**COMPLETE, 'mode': 'drive'})
        self.assertIsNone(self.answer({'answers': {}}))
        values = self.graph.get_state(self.config).values
        self.assertNotIn('flight_trends', values)
        self.assertNotIn('flight_offers', values)
        self.flights.assert_not_called()
        self.assertEqual(values['hotel_options']['status'], 'empty')

    def test_empty_location_tables_are_reported(self):
        empty = location_engine(filled=False)
        self.addCleanup(empty.dispose)
        with patch('services.agent.nodes.extract.SessionLocal', sessionmaker(bind=empty)), \
             self.assertRaises(LocationDataMissing):
            self.start(COMPLETE)

    # fenced or wrapped JSON from the AI

    def test_fenced_json_reply_is_saved(self):
        self.ai.side_effect = ['```json\n{"origin": "Chicago", "destination": "Denver"}\n```']
        card = self._pause(self.graph.invoke(start_state('Chicago to Denver', 'mock'), self.config))
        self.assertEqual(self.constraints()['origin'], 'Chicago')
        self.assertEqual(card['card']['field'], 'mode')  # origin and destination aren't asked

    def test_text_around_json_reply_is_saved(self):
        self.start({'destination': 'Denver'})
        self.ai.side_effect = ['Here are the details: {"origin": "Chicago"} Hope that helps!']
        self._pause(self.graph.invoke(Command(resume={'text': 'Chicago'}), self.config))
        self.assertEqual(self.constraints()['origin'], 'Chicago')

    def test_reply_without_json_object_saves_nothing(self):
        for reply in ('not json', '["Chicago"]', '{"origin": "Chicago"'):
            with self.subTest(reply=reply):
                self.assertEqual(parse_json_object(reply), {})
        self.start({'destination': 'Denver'})
        self.ai.side_effect = ['["Chicago"]']
        card = self._pause(self.graph.invoke(Command(resume={'text': 'Chicago'}), self.config))
        self.assertEqual(card['card']['field'], 'origin')
        self.assertEqual(card['error'], COULD_NOT_UNDERSTAND)


class WindowReturnValidationTests(unittest.TestCase):
    """Date compatibility in Python, independent of AI, databases, and search APIs."""

    def test_return_can_fall_inside_or_after_the_departure_window(self):
        for back in ('2099-03-01', '2099-03-15', '2099-04-05'):
            with self.subTest(return_date=back):
                trip = TripConstraints(**FLEXIBLE, return_date=back)
                self.assertEqual(trip.return_date.isoformat(), back)
                self.assertEqual(trip.flexible_start.isoformat(), '2099-03-01')
                self.assertEqual(trip.flexible_end.isoformat(), '2099-03-31')
                self.assertIsNone(trip.depart_date)
                self.assertEqual(date_missing(trip), [])

    def test_return_and_nights_fit_window_boundaries_and_year_rollover(self):
        cases = (('2099-03-01', '2099-03-31', '2099-03-03', 2),
                 ('2099-03-01', '2099-03-31', '2099-03-15', 2),
                 ('2099-03-01', '2099-03-31', '2099-04-02', 2),
                 ('2099-12-01', '2099-12-31', '2100-01-02', 2))
        for start, end, back, nights in cases:
            with self.subTest(start=start, return_date=back):
                trip = TripConstraints(**{**FLEXIBLE, 'flexible_start': start,
                                         'flexible_end': end, 'return_date': back,
                                         'trip_nights': nights})
                self.assertEqual(trip.return_date.isoformat(), back)
                self.assertEqual(trip.trip_nights, nights)
                self.assertEqual(trip.flexible_start.isoformat(), start)
                self.assertEqual(trip.flexible_end.isoformat(), end)
                self.assertIsNone(trip.depart_date)  # compatibility checks keep the original window

    def test_impossible_window_return_and_nights_combinations_are_rejected(self):
        cases = ({'return_date': '2099-02-28'},
                 {'return_date': '2099-03-02', 'trip_nights': 2},
                 {'return_date': '2099-04-03', 'trip_nights': 2})
        for values in cases:
            with self.subTest(values=values), self.assertRaises(ValidationError):
                TripConstraints(**FLEXIBLE, **values)

    def test_known_return_does_not_replace_missing_departure_information(self):
        trip = TripConstraints(**{**COMPLETE, 'depart_date': None})
        self.assertEqual(date_missing(trip), ['depart_date'])


class DemoParseLineTests(unittest.TestCase):
    """The terminal demo turns lines into answers the way the frontend's widgets would."""

    def test_picker_lines_become_values(self):
        self.assertEqual(parse_line(QUESTIONS['trip_type'], 'Round'), {'value': 'round_trip'})
        self.assertEqual(parse_line(QUESTIONS['mode'], 'fly'), {'value': 'fly'})
        self.assertEqual(parse_line(QUESTIONS['budget'], '$1,200'), {'value': 1200})
        self.assertEqual(parse_line(QUESTIONS['max_connections'], '0'), {'value': 0})
        self.assertEqual(parse_line(QUESTIONS['depart_date'], '2099-03-01 to 2099-03-05'),
                         {'value': {'start': '2099-03-01', 'end': '2099-03-05'}})

    def test_lines_that_dont_fit_a_picker_are_asked_again(self):
        self.assertIsNone(parse_line(QUESTIONS['return_date'], 'dec 15'))
        self.assertIsNone(parse_line(QUESTIONS['travelers'], 'me and 3 friends'))
        self.assertIsNone(parse_line(QUESTIONS['mode'], 'train'))

    def test_text_cards_and_allow_text_send_text(self):
        self.assertEqual(parse_line(QUESTIONS['origin'], "O'Hare"), {'text': "O'Hare"})
        self.assertEqual(parse_line(QUESTIONS['depart_date'], 'sometime in march'),
                         {'text': 'sometime in march'})


class ClaudeCallTests(unittest.TestCase):
    """llm.generate with the Anthropic client faked; never calls the real API."""

    def setUp(self):
        for name, value in {'ANTHROPIC_API_KEY': 'test-key'}.items():
            patcher = patch.object(llm.settings, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch('services.agent.llm.Anthropic')
        self.client_class = patcher.start()
        self.addCleanup(patcher.stop)
        self.create = self.client_class.return_value.messages.create

    def reply(self, *blocks, stop_reason='end_turn'):
        self.create.return_value = SimpleNamespace(content=list(blocks), stop_reason=stop_reason)

    def test_returns_text_and_sends_prompt(self):
        self.reply(SimpleNamespace(type='thinking', thinking=''),
                   SimpleNamespace(type='text', text=' {"origin": "Chicago"} '))
        self.assertEqual(llm.generate('claude-haiku-5-5', EXTRACT_PROMPT, 'context'), '{"origin": "Chicago"}')
        self.assertEqual(self.client_class.call_args.kwargs['api_key'], 'test-key')
        sent = self.create.call_args.kwargs
        self.assertEqual(sent['model'], 'claude-haiku-5-5')
        self.assertIs(sent['system'], EXTRACT_PROMPT)
        self.assertEqual(sent['messages'], [{'role': 'user', 'content': 'context'}])
        self.assertEqual(sent['output_config'], {'effort': 'low'})

    def test_missing_key_fails_before_calling(self):
        with patch.object(llm.settings, 'ANTHROPIC_API_KEY', None):
            with self.assertRaisesRegex(RuntimeError, 'ANTHROPIC_API_KEY'):
                llm.generate('m', 'i', 'c')
        self.create.assert_not_called()

    def test_cut_off_declined_or_empty_reply_raises(self):
        for stop_reason, blocks in (('max_tokens', [SimpleNamespace(type='text', text='{"ori')]),
                                    ('refusal', []), ('end_turn', [])):
            with self.subTest(stop_reason=stop_reason):
                self.reply(*blocks, stop_reason=stop_reason)
                with self.assertRaises(RuntimeError):
                    llm.generate('m', 'i', 'c')

    def test_api_errors_become_short_messages_without_the_key(self):
        request = httpx.Request('POST', 'https://api.anthropic.com/v1/messages')
        response = httpx.Response(401, request=request)
        self.create.side_effect = anthropic.AuthenticationError('bad key', response=response, body=None)
        with self.assertRaises(RuntimeError) as caught:
            llm.generate('m', 'i', 'c')
        self.assertIn('rejected', str(caught.exception))
        self.assertNotIn('test-key', str(caught.exception))

if __name__ == '__main__':
    unittest.main()
