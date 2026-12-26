# Mod the Show Manager 0.14.1 (rad1n5ky's fork)

- **Textures whose height isn't a power of two** (network logos and others) export and import correctly, smaller mips included.
- **Normal maps and see-through colours** keep their values in the smaller mips, so replaced uniforms no longer turn black or shiny at a distance.
- **Saved texture packs** carry the right data size in their header, so other tools can read them.
- **Packs written by Fastball Mod Manager** can be read and replaced; before, the game drew noise in their place.
- **Code mods** keep Fastball's own fixes (the walk-up freeze) when the game is rebuilt, and Fastball's folder is found by itself.
- **Updates** come from this fork.

Press Rebuild Game once in Code Mods after updating, if you use code mods.
