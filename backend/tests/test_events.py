"""emit(): progress events reach graph.stream(stream_mode="custom") and nothing else."""

import unittest
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from services.agent.events import emit, money


class S(TypedDict, total=False):
    done: bool


def node(state: S) -> dict:
    emit("say", text="Working.")
    return {"done": True}


def graph():
    builder = StateGraph(S)
    builder.add_node("work", node)
    builder.add_edge(START, "work")
    builder.add_edge("work", END)
    return builder.compile()


class EmitTests(unittest.TestCase):
    def test_outside_a_graph_it_does_nothing(self):
        emit("say", text="nobody listening")   # a node called directly, as unit tests do

    def test_invoke_ignores_events(self):
        self.assertEqual(graph().invoke({}), {"done": True})

    def test_stream_carries_the_event_and_its_node(self):
        chunks = list(graph().stream({}, stream_mode=["custom", "updates"]))
        self.assertEqual(chunks, [("custom", {"type": "say", "node": "work", "text": "Working."}),
                                  ("updates", {"work": {"done": True}})])

    def test_money_is_whole_dollars(self):
        self.assertEqual(money(1234.56), "$1,235")


if __name__ == "__main__":
    unittest.main()
