# Virtual M6

Open `M6.html` directly in a browser on the library Mac. Audio comes from the relative ../library link. Keep the HTML in this directory. The silent inline version uses a playback clock and embeds no audio or file paths. Both include library metadata and artwork, so the generated files stay local and outside Git.

Rebuild both from the project root with `pipeline/.venv/bin/python simulator/build.py` using the existing mutagen and ffmpeg tooling. Edit `player.html` for design iterations. The builder only reads the library. No device connection, firmware, or server is involved.

The 240 × 320 design matches the [stock display resources](../firmware/README.md#running-stock-ui-code-offline). The controls approximate the photographed M6. The 2 × 2 layout and immediate playback are initial proposals. Albums use the standalone album folders, playlists use the grouped mixes and Essentials folders, and artists use track tags with representative cover art. Some artists share artwork. Power, lock and volume model behavior within the demo only.

Try moving from Disney Princess to Gabby's Dollhouse, pressing center, skipping a track and pressing Back. The same cover should still be selected. Hold Down for 550 ms on a cover to try the alternate action. Hold Back to return home. Tap M to cycle tabs. The tab icons and grid scrollbar fade together after three seconds, expanding the covers. Changing cover size leaves the visibility timer alone. Hold M for 550 ms to toggle between one big cover and a 2 × 2 grid at the same selection. From other screens this returns to the last cover shelf. Tab works as M even while typing in Search. The 3 × 3 experiment remains available in the dropdown. In Search use the pad and center, or type and press Return. The side controls are also clickable. Reset clears playback and navigation while retaining the current design choices.

The five icons represent Artists, Albums, Playlists, Movies & Shows and Search. Tap M once from Playlists for the filmstrip. Movie groups link to existing songs across collections. The Bluey album also references its eighth track in Kids Party. The bright arrow at either end of the scrollbar indicates more pages in that direction. Up and down stop at the edges of the grid. Left and right still wrap.

Search returns matching tracks. It checks each title, performing artist, original album from the library index, collection name and show name independently. A playlist name matches every track in it. Capitalization, spacing, accents and punctuation are ignored.

Tap power for a two-second battery display. The demo battery selector drives the yellow warning at 20% and the red warning at 10%. After 15 seconds of inactivity the display dims. At 30 seconds it sleeps while music continues. The first press wakes it without taking another action.

Hold center or Enter for 550 ms to shuffle all tracks from any active screen. Hold the music button or Space to shuffle the highlighted collection or the playing collection. During playback this keeps the current song and randomizes what follows. In a search results list it uses the highlighted track’s collection. Repeat the same hold to restore sequential order at the current track. Playing a new selection clears shuffle. The crossed arrows on Now Playing indicate shuffle.

See [custom artwork](../pipeline/README.md#custom-artwork) for portrait and collection overrides.

Hold the side power button for five seconds to fill the red ring. Releasing early cancels shutdown. Tap once to turn the player back on. The demo opens the cover grid and resumes audio only if it was playing at shutdown. A paused track stays paused. Tap ♪ to return to the song. This state lasts within the open demo and clears on Reset or reload. P also works outside Search, where it types a letter. Volume shows mute at zero and one to four sound waves in 25% bands.

Now Playing uses the full 232 px cover with no header. The builder samples each collection cover once, weighting vivid colors more heavily. A dark gradient in that hue keeps the footer readable. The same gradient follows the selected cover while browsing artists, albums and playlists at any grid size. Pausing adds a badge over the artwork.

Pages and tracks slide into view over 190 ms. Changing grid size uses a short zoom. These transitions respect reduced motion. In Now Playing, tap left or right to change songs. Hold for 550 ms to move five seconds, then scan at 15 seconds per second. The preview stays inside the track. Release to seek once and continue playing or stay paused.
