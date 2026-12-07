# UI/UX feedback: `frontend` branch (PR #46)

Tested locally against the real backend at `08dad3e`.

## What's working well

- The visuals are excellent. The animations feel polished, and the live airport search
  on the map is a highlight.

## Layout

1. **The sidebar takes up too much of the screen.** With the chat-log sidebar open
   alongside the main panel, they cover most of the map. Suggestion: hide or collapse the
   chat log while a trip is being planned.
   - **Addressed:** the sidebar collapses into a round button inside the chat panel when
     planning starts, and the panel slides left; the button (or the sidebar's own collapse
     button) toggles it.
2. **The scroll position is wrong when planning finishes.** The view lands mid-page,
   around the fare chart, instead of at the top of the results. It should scroll to the
   top. This should be a quick fix.
   - **Addressed:** a finished plan now scrolls to the top of the results (the boarding
     pass), and the chat follows the agent's progress while it searches.

## Navigation

3. **The logo doesn't go anywhere.** Clicking the TravelAgentic logo or the airplane icon
   should return to the home page. Right now neither is clickable.
   - **Addressed:** the logo starts over like the sidebar's **+ New** (`onHome` in
     `Nav.tsx`).
4. **"New chat" and "New trip" do the same thing but are labelled differently.** Merge
   them into one button, or give them distinct behaviour that matches their names.
   - **Addressed:** "New trip" was removed from the nav; the sidebar's **+ New** is the
     one way to start.
5. **There's no way to go back a step during planning.** If a user picks the wrong option
   (for example, the wrong city), they can't return to the previous question.
   - **Addressed:** question cards have a **Back** button (`POST /api/trips/{id}/back`)
     that returns to the previous question.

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
   - **Addressed:** the fare card leads with those facts in sentences (`fareFacts.ts`,
     worked out in code); the chart sits behind a "Display fare chart" button.
7. **Consider removing the "Skip to results" button.**
7. **Consider removing the "Skip to results" button.**
   - **Addressed:** removed; "2× speed" stays.

## Map

8. **There's a camera glitch right before planning starts.** The map zooms toward the
   destination for about half a second, then jumps back into the new planning animation.
   The brief zoom should be removed so the transition is smooth.
   - **Addressed:** until the first live step plays, the map holds the same route view
     that step uses, so there's no dive and jump back.

## Agent / chat (bugs)

9. **"Plan again from this chat" doesn't work.**
9. **"Plan again from this chat" doesn't work.**
   - **Addressed:** it works in testing; a related bug was fixed, where a re-plan lost
     answers given on question cards and replies mixed in the earlier plan.
10. **The agent doesn't carry chat context into planning.** I asked, "Which hotel is
    closest to Disney World?" The agent suggested planning again, then made me re-enter
    all the trip details from scratch. It said it would set the destination to Disney
    World, but the plan still used Orlando city as the destination. Two issues here:
    - Details already given in the chat should carry over, so the user isn't asked again.
    - The agent's promise and the result didn't match. Either support a specific place
      like Disney World as the hotel search center, or don't claim to.
    - **Addressed:** "Plan again" now carries the last plan's details (including card
      answers), and a place to stay near ("Walt Disney World Resort") centers the hotel
      search; the chat only offers changes the planner supports, and the summary says so
      when it couldn't use the place.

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
    - **Addressed:** `start_trip` runs the daily plan check before creating the chat, with
      a test that the next plan over the limit returns 429.
12. **Starting a new chat can delete a chat that is still planning.** When a user creates
    their 31st chat, `new_chat` calls `_forget` on the oldest one, which deletes its
    saved agent state. `_forget` doesn't check `_busy`. If that oldest chat is mid-run,
    its checkpoint is deleted while the worker thread is still using it, and the
    worker's summary step then saves a message for a chat that no longer exists. It's
    rare, but it would fail in a confusing way.
    - Suggested fix: in `_forget`, skip chats whose thread is in `_busy`; they get cleaned
      up next time.
    - **Addressed:** `_forget` skips chats that are planning or answering; the next new
      chat deletes them.

## Other changes

Not from this feedback, made on the branch since it was written:

- **Sign-out clears private data:** logging out or an expired session clears trips,
  messages and chat lists, and revokes the session's tokens.
- **Email verification and password recovery:** password sign-in needs a verified email,
  and a forgotten password can be reset by an emailed link (sent through Gmail SMTP).
- **Auth hardening:** sign-in attempts and the email-link routes are rate-limited, and
  validation errors no longer echo what was typed (such as passwords).
- **Frontend tests:** `npm test` runs every self-check and `npm run test:e2e` the
  Playwright browser tests, with stubbed API calls; test output is no longer tracked.
- **Driving trips:** a drive is no longer asked one-way or round trip; it's asked how many
  nights instead (required), so it can't end with no hotels.
- **Boarding pass:** a one-way flight shows "One-way" in the corner and "Stay" in the box,
  instead of a wrapped "One-way · Stay" label.
- **Chat wording:** replies no longer show internal field names, write money as dollars,
  and name the real re-plan button.
- **Results map:** scrolling the results no longer moves the map; a round button at its
  top right switches between the route and the hotels.
- **Sidebar polish:** the collapse button uses the same sidebar icon, and expanding no
  longer flashes.
- **New logo:** a rolling suitcase with a sparkle cut out of it, in a light green ring
  (the favicon is the suitcase alone), since the app plans whole trips, not just flights.
