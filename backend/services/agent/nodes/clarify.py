from langgraph.types import interrupt
from pydantic import ValidationError

from services.agent.state import TRIP_NIGHTS_MAX, TRIP_NIGHTS_MIN, TripConstraints, TripState

# "input" tells the frontend which widget to render for each field
QUESTIONS = {
    "origin":            {"text": "Where are you leaving from?", "input": "text"},
    "destination":       {"text": "Where do you want to go?", "input": "text"},
    # Asked right after their city when it fits several US places; build_card fills in the
    # city and the options from state["place_choices"]. Typing another city is allowed.
    "origin_place":      {"text": "Which {city} do you mean?", "input": "choice", "allow_text": True, "options": []},
    "destination_place": {"text": "Which {city} do you mean?", "input": "choice", "allow_text": True, "options": []},
    "mode":              {"text": "Do you want to fly or drive?", "input": "choice", "options": [{"value": "fly", "label": "Fly"}, {"value": "drive", "label": "Drive"}]},
    "trip_type":         {"text": "One-way or round trip?", "input": "choice", "options": [{"value": "one_way", "label": "One-way"}, {"value": "round_trip", "label": "Round trip"}]},
    "depart_date":       {"text": "When do you want to leave?", "input": "date_or_range", "allow_text": True},
    "return_date":       {"text": "When do you want to come back?", "input": "date"},
    # Asked instead of a return date when the departure is a window ("any day in
    # December") and the user gave no return date: the trip's length is what fits a
    # flexible departure. A number box, so the answer is saved without an AI call.
    "trip_nights":       {"text": "How many nights do you want to stay?", "input": "number", "min": TRIP_NIGHTS_MIN, "max": TRIP_NIGHTS_MAX},
    "travelers":         {"text": "How many people are traveling?", "input": "number", "min": 1, "max": 9},
    "budget":            {"text": "What's your total budget for the whole trip (everyone), in USD?", "input": "number", "min": 1},
    "max_connections":   {"text": "Most layovers you're okay with?", "input": "choice", "options": [{"value": 0, "label": "Nonstop only"}, {"value": 1, "label": "Up to 1 stop"}, {"value": 2, "label": "Up to 2 stops"}]},
    "activities":        {"text": "Any activities you're interested in?", "input": "text"},
    "hotel_preferences": {"text": "Anything you want in a hotel?", "input": "text"},
}

# Shown on the same card again when a fixed answer is rejected
ERROR_TEXT = {
    "origin":      "Enter the city you're leaving from.",
    "destination": "Enter the city you want to go to.",
    "origin_place":      "Choose one of these places, or type the city with its state.",
    "destination_place": "Choose one of these places, or type the city with its state.",
    "mode":        "Choose Fly or Drive.",
    "trip_type":   "Choose One-way or Round trip.",
    "depart_date": "Pick a date or range from today on, with the end after the start.",
    "return_date": "Pick a return date after your departure.",
    "depart_date_drive": "Pick one day from today on: a road trip needs an exact departure day.",
    "trip_nights": f"Enter a number of nights from {TRIP_NIGHTS_MIN} to {TRIP_NIGHTS_MAX}.",
    "travelers":   "Enter a number from 1 to 9.",
    "budget":      "Enter a budget of at least $1.",
}

# Shown when a typed answer couldn't be used
# Hotel wishes on a one-way trip without nights: there's no stay to search hotels for
NIGHTS_FOR_HOTELS = "Add how many nights you're staying to search hotels, or clear the hotel card to skip them."
COULD_NOT_UNDERSTAND = "Sorry, I couldn't understand that. Please try again."

# Shown on the city card again when a typed city isn't a US place we know
PLACE_NOT_FOUND = "We couldn't find that city in the US. Try adding the state, like \"Greenville, SC\"."


DATE_FIELDS = ["depart_date", "return_date", "flexible_start", "flexible_end"]


def bad_fields(e: ValidationError) -> set[str]:
    """Return the names of the fields that caused this validation error."""
    bad = set()
    for err in e.errors():
        if not err["loc"]:
            bad.update(DATE_FIELDS)
            # A model-level date error can also come from nights not fitting a window.
            bad.add("trip_nights")
        else:
            bad.add(err["loc"][0])
    return bad


def stale_dates(current: TripConstraints, answers: dict) -> dict:
    """Null the return date or trip length that a new value for the other makes stale.

    TripConstraints.normalize_dates derives one from the other, and lets return_date
    win when both are set. Without this, a saved return date computed from "4 nights"
    would win over a new "actually 6 nights" instead of being derived again from it.
    Only an exact departure needs these resets. With a departure window, return_date
    and trip_nights are separate user constraints: changing one must not erase the
    other. Date validation checks whether they can fit together. Switching from an
    exact date to a window drops the old return date unless the same answer states one.
    """
    exact = answers.get("depart_date", current.depart_date) is not None
    if current.depart_date is not None and not exact and "return_date" not in answers:
        # Switching from an exact date to a window: the saved return was stated or derived
        # for the old date, and would pin the window to it. Keep the nights.
        return {"return_date": None}
    if "trip_nights" in answers and "return_date" not in answers and exact:
        return {"return_date": None}
    if "return_date" in answers and "trip_nights" not in answers and exact:
        return {"trip_nights": None}
    return {}


def merge_answers(current: TripConstraints, answers: dict) -> TripConstraints:
    """Merge the user's form answers into the current constraints.

    Bad answers are dropped so compute_missing() asks for them again.
    """
    answers = dict(answers)
    while True:
        try:
            return TripConstraints(**{**current.model_dump(), **answers, **stale_dates(current, answers)})
        except ValidationError as e:
            to_drop = bad_fields(e) & answers.keys()
            if not to_drop:
                return current
            for field in to_drop:
                answers.pop(field)

# The hotel card's tags. Clicking one adds it to the answer; the AI reads the answer back
# into hotel_amenities (these words map onto its tag list), hotel_area and hotel_preferences.
HOTEL_TAG_LABELS = {"wifi": "WiFi", "breakfast": "Breakfast", "parking": "Parking", "pool": "Pool", "gym": "Gym",
                    "ev charging": "EV charging", "24-hour front desk": "24-hour front desk"}
COMMON_HOTEL_TAGS = ["breakfast", "pool", "parking", "wifi", "gym"]


def hotel_tag(tag: str) -> str:
    return HOTEL_TAG_LABELS.get(tag, tag[:1].upper() + tag[1:])


def near_tag(place: str) -> str:
    """ "Walt Disney World Resort, Orlando, FL" -> "Near Walt Disney World Resort" """
    return f"Near {place.split(',')[0].strip()}"


def hotel_card_extras(c: TripConstraints, area_suggestion: str | None) -> dict:
    """What the hotel card starts with (the request's hotel wishes, as tags and text, so they
    can be changed) and the tags it offers: common amenities and the AI's place to stay near."""
    chosen = [hotel_tag(tag) for tag in c.hotel_amenities or []]
    if c.hotel_area:
        chosen.append(near_tag(c.hotel_area))
    offered = [hotel_tag(tag) for tag in COMMON_HOTEL_TAGS if tag not in (c.hotel_amenities or [])]
    if area_suggestion and not c.hotel_area:
        offered.append(near_tag(area_suggestion))
    return {"tags": offered, "prefill": {"tags": chosen, "text": c.hotel_preferences or ""}}


def wants_hotel(c: TripConstraints, answers: dict) -> bool:
    """Whether the hotel card asks for hotels: its answer has text, or (left as it was) it
    started filled in with the request's hotel wishes. A cleared card answers ""."""
    answer = answers.get("hotel_preferences")
    if isinstance(answer, dict) and "text" in answer:
        return bool(str(answer["text"]).strip())
    return bool(c.hotel_amenities or c.hotel_area or c.hotel_preferences)


def build_card(field: str, c: TripConstraints, place_choices: dict | None = None,
               area_suggestion: str | None = None) -> dict:
    card = {"field": field, **QUESTIONS[field]}
    if field == "hotel_preferences":
        card.update(hotel_card_extras(c, area_suggestion))

    if field in ("origin_place", "destination_place"):
        # Built from what extract saved: no database lookup before interrupt()
        options = list((place_choices or {}).get(field, []))
        city = options[0]["label"].split(" (")[0].split(",")[0] if options else "city"
        card.update(text=card["text"].format(city=city), options=options)
    elif field == "depart_date" and c.mode == "drive":
        # A drive's hotels are booked from one day: no range (compute_missing)
        card.update(text="Which day do you want to leave?", exact_only=True)
        if c.flexible_start and c.flexible_end:
            card["hint"] = (f"A road trip needs one departure day. You said between "
                            f"{c.flexible_start:%b %-d} and {c.flexible_end:%b %-d}.")
    elif field == "return_date":
        # A return can fall inside the departure window. Its minimum is the
        # earliest possible departure, not the end of the window.
        earliest_departure = c.depart_date or c.flexible_start
        if earliest_departure is not None:
            card["min"] = earliest_departure.isoformat()

    return card


def to_pending(card: dict, answer) -> dict:
    """Tag a resume answer with the card it answers, for extract."""
    if not isinstance(answer, dict) or ("value" in answer) + ("text" in answer) != 1:
        raise ValueError('Resume with {"value": ...} or {"text": ...}.')
    kind = "value" if "value" in answer else "text"
    # Enforce the card's input type here, not only in the frontend: picker cards never
    # cost an AI call, and text cards always get the AI's cleanup ("O'Hare" -> "Chicago")
    if kind == "text" and card["input"] != "text" and not card.get("allow_text"):
        raise ValueError(f'{card["field"]} takes a picked value: resume with {{"value": ...}}.')
    if kind == "value" and card["input"] == "text":
        raise ValueError(f'{card["field"]} takes typed text: resume with {{"text": ...}}.')
    return {"field": card["field"], "question": card["text"], kind: answer[kind]}

def clarify(state: TripState) -> dict:
    """Pause with a card for the first missing field; pass the answer to extract."""
    # Resuming re-runs this node, so everything before interrupt() only reads state
    c = TripConstraints(**state["constraints"])
    card = build_card(state["missing"][0], c, state.get("place_choices"))
    answer = interrupt({"type": "required_question", "card": card,
                        "error": state.get("field_error")})
    try:
        pending = to_pending(card, answer)
    except ValueError:
        # Raising here would leave the chat stuck; extract shows the card again with its error
        pending = {"field": card["field"], "question": card["text"], "rejected": True}
    return {"pending_answers": [pending]}
