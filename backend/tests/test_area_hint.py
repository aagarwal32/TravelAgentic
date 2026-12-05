"""The hotel card's AI area tag: one short place name, or None for anything else."""
import unittest
from unittest.mock import patch

from services.agent.llm import LLMError
from services.agent.nodes import area_hint
from services.agent.state import Place, TripConstraints

ORLANDO = TripConstraints(destination="Orlando", destination_place=Place(
    id="us-fl-orlando", city="Orlando", state="FL", latitude=28.54, longitude=-81.38, airports=["MCO"]), activities=["theme parks"])


class AreaHintTests(unittest.TestCase):
    def suggest(self, reply, c=ORLANDO):
        with patch.object(area_hint, "generate", side_effect=[reply] if isinstance(reply, str) else reply) as ai:
            return area_hint.suggest_area("claude-test", c), ai

    def test_a_short_name_from_the_reply(self):
        name, ai = self.suggest('{"name": "Disney World"}')
        self.assertEqual(name, "Disney World")
        self.assertIn('"theme parks"', ai.call_args.args[2])   # the activities guide it

    def test_anything_else_is_none(self):
        for reply in ('{"name": null}', 'no idea', '{"name": ""}', '{"name": "' + 'x' * 60 + '"}', LLMError("down")):
            with self.subTest(reply=reply):
                self.assertIsNone(self.suggest(reply if isinstance(reply, str) else [reply])[0])

    def test_no_call_without_a_destination(self):
        name, ai = self.suggest('{"name": "Disney World"}', TripConstraints())
        self.assertIsNone(name)
        ai.assert_not_called()


if __name__ == "__main__":
    unittest.main()
