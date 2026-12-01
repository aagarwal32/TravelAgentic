# UI/UX feedback: `frontend` branch (PR #46)

Tested locally against the real backend at `08dad3e`.

## What's working well

- The visuals are excellent. The animations feel polished, and the live airport search
  on the map is a highlight.

## Layout

1. **The sidebar takes up too much of the screen.** With the chat-log sidebar open
   alongside the main panel, they cover most of the map. Suggestion: hide or collapse the
   chat log while a trip is being planned.
2. **The scroll position is wrong when planning finishes.** The view lands mid-page,
   around the fare chart, instead of at the top of the results. It should scroll to the
   top. This should be a quick fix.

## Navigation

3. **The logo doesn't go anywhere.** Clicking the TravelAgentic logo or the airplane icon
   should return to the home page. Right now neither is clickable.
4. **"New chat" and "New trip" do the same thing but are labelled differently.** Merge
   them into one button, or give them distinct behaviour that matches their names.
5. **There's no way to go back a step during planning.** If a user picks the wrong option
   (for example, the wrong city), they can't return to the previous question.

## Results

6. **Replace the "Typical fare on this route" chart with one line.** The chart plots
   historical average fares by quarter for each nearby airport. Those aren't prices for
   the user's dates, so they don't help with the decision in front of them. The two
   useful facts fit in a sentence:
   - how today's fare compares with the typical fare
   - whether a nearby airport saves money

   For example: *"This fare is $40 below typical for this route; flying from MDW saves
   about $25 each way."* If we want the chart for a demo, it can sit behind a "Show fare
   history" toggle instead of being shown by default.
7. **Consider removing the "Skip to results" button.**

## Map

8. **There's a camera glitch right before planning starts.** The map zooms toward the
   destination for about half a second, then jumps back into the new planning animation.
   The brief zoom should be removed so the transition is smooth.

## Agent / chat (bugs)

9. **"Plan again from this chat" doesn't work.**
10. **The agent doesn't carry chat context into planning.** I asked, "Which hotel is
    closest to Disney World?" The agent suggested planning again, then made me re-enter
    all the trip details from scratch. It said it would set the destination to Disney
    World, but the plan still used Orlando city as the destination. Two issues here:
    - Details already given in the chat should carry over, so the user isn't asked again.
    - The agent's promise and the result didn't match. Either support a specific place
      like Disney World as the hotel search center, or don't claim to.

## Backend (found in code review)

11. **`POST /api/trips` skips the plan limits.** `routes/chats.py` caps plans at 15 per
    user per day and 5 per chat, because each plan can make up to 10 Duffel searches.
    The check (`chats._check(..., "plans")`) only runs in `POST /api/chats/{id}/plan`.
    `start_trip` in `routes/trips.py` creates a chat and starts planning without it. A
    signed-in user can start unlimited plans from the query box. Old chats are deleted
    after 30, so they never hit a cap. With the live Duffel key in the shared `.env`,
    this matters.
    - Suggested fix: call the same plan check in `start_trip` before `new_chat`, and add
      a test that the 16th `POST /api/trips` in a day returns 429.
12. **Starting a new chat can delete a chat that is still planning.** When a user creates
    their 31st chat, `new_chat` calls `_forget` on the oldest one, which deletes its
    saved agent state. `_forget` doesn't check `_busy`. If that oldest chat is mid-run,
    its checkpoint is deleted while the worker thread is still using it, and the
    worker's summary step then saves a message for a chat that no longer exists. It's
    rare, but it would fail in a confusing way.
    - Suggested fix: in `_forget`, skip chats whose thread is in `_busy`; they get cleaned
      up next time.
