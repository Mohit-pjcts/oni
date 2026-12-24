# 0016. The City replaces the Atlas

Accepted 2026-12-24. The main screen was a flat relief map of the Vault, drawn by 380 lines of our own WebGL. Mohit wanted a place that
Oni moves through, and chose a harbour city like an architect's model, after trying a live preview beside the real dashboard.

Three things could have made it worse than the map, and shaped it:

- **A picture that says less.** Every building is a Note and every tower a group of tools. Whatever is only scenery has no name, no lit
  window and no magenta. Names are page text, and the overview can be read without flying.
- **A heavy page.** three.js is 153 kB compressed, six times the old map. It loads after the conversation and never on a phone. Nothing
  is drawn while the city is still, hidden or behind another page. Phones and slow graphics get the same city as a flat 2D plan.
- **A city that is new every day.** Notes come every day, and a layout that starts over would teach nobody where things are. Districts
  keep empty plots, and each browser remembers who stands where. The ground is shared out again only when a district outgrows its room.

react-three-fiber was not used: it decides when frames are drawn, and that decision is what keeps the page light. The backend gives one
new number, the length of a note.

The cost: two views to keep alike, and places that differ between two browsers, since the plots are remembered in each.
