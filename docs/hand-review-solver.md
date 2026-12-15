# Sending favorites to a solver review (PreflopAdvisor)

After a session, the selected favorites in the Hand Viewer can be exported with
**Selected hands (N) → Export the favorites for solver review…**. It writes the
same document as the per-hand **Solver review** dialog (#328): the version 1
preflop review that PreflopAdvisor's "Load a hand review" opens, one entry per
hand. One builder, no second solver interface. (The whole-hand export of #448 is
a different format, for postflop study tools, and is not what this menu writes.)

## What is sent, what is not

- Only the hands you selected on screen, and of those only the favorites. The
  "All matching results" group never offers it.
- The document describes each hand's preflop (hero, positions, stacks, actions).
  Notes, tags, review status and bookmarks are never written to it.
- Sending changes nothing: no hand, no note, no tag, no review status. Recording
  what the solver said stays your own step.

## Hands that cannot be described

A hand the review cannot describe exactly (an unsupported game, straddle or
action sequence, no hero) is left out with the review's own reason code, listed
in the summary. It is never mapped to a nearby situation, and it stays a
favorite. A selected hand that is not a favorite, or whose hand data is not
loaded, is also reported. If nothing can be described, no file is written.

## Prerequisites and limits

PreflopAdvisor is not required: the result is a JSON file you can open there
later. Nothing here touches the live HUD or runs during play.

Not done: opening the file straight in PreflopAdvisor from this menu, a
Replayer entry for marked hands, and recording findings from the solver back
into a note.
