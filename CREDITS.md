# Credits

lovelylyrics is a port of [ilovelyrics](https://github.com/Wizhill05/ilovelyrics) (commit `ca7535b`)
by Wizhill05, with contributions from Rishi-Bhati. It is licensed under the GPL-3.0, like the original.

Copied unchanged from ilovelyrics (see each file's history there):

- `bridge/lyric-bridge.c` (`src/lyric-bridge.c`)
- `helper/lovelylyrics/vendor/lyricsFetch.py`, `lyricsStore.py` (`package/contents/ui/tools/`)
- `tests/ref/fake_player.py` and the reference tests in `tests/ref/` (paths adjusted, Spotify Direct tests removed)

Ported to the web from ilovelyrics' QML and JavaScript: the lyric clock (`LyricBackend.qml`), the word
sweep (`SpicyWordLine.qml`), the lyric sheet (`FullRepresentation.qml`), the timing panel
(`SyncPanel.qml`) and the themes (`MinimalCinemaTheme.qml`, `ChalkCinemaTheme.qml`,
`WordCinemaTheme.qml`).

Used nearly as they are (only the QML `.pragma`/`.import` lines became ES module imports and exports):
`web/js/engines/chalkEngine.js`, `chalkDoodles.js`, `wordEngine.js`, `wordGrammar.js`, `wordFont.js`,
`wordList.js`, and `web/img/word-icons.png`. The shaders `chalk.frag`, `crt.frag` and `glow.frag` were
converted to GLSL ES 3.00 (`tools/convert_word_shaders.py` does it for the Word ones).

Third-party material carried over with the Word theme keeps its notices: the Liberation glyphs
(SIL Open Font License 1.1) and the SCOWL word list. See `web/vendor/NOTICES.md`.

The Tunnel theme is new here. Its video, camera track and matte (`web/media/tunnel/`) are rendered
from `tools/tunnel/build_scene.py`, which builds the tunnel and the drive in Blender from code. The
car's interior is based on "2018 Porsche 911 Carrera 4 GTS (detail interior)"
(<https://sketchfab.com/3d-models/2018-porsche-911-carrera-4-gts-detail-interior-8103f39eb5564a53ae0719eabc999704>)
by Siddharth K (<https://sketchfab.com/Siddharth2013.>), licensed under CC-BY-4.0
(<http://creativecommons.org/licenses/by/4.0/>). Changed here: badge, mirror and roof removed, night-time
materials, lit dials (`tools/tunnel/car/`). The other cars are these models, all CC-BY-4.0 from Sketchfab, fetched
by `tools/tunnel/cars.py` and changed (new paint, glass, tail lights, spinning wheels, a driver):
[Mercedes E Class W212](https://sketchfab.com/3d-models/119c5e10733142b197aa53b86f6aeb04) by Peter_D,
[Tesla 2018 Model 3](https://sketchfab.com/3d-models/5ef9b845aaf44203b6d04e2c677e444f) by Ameer Studio,
[Honda Fit](https://sketchfab.com/3d-models/240e909a9180493ebdc1def6cbdde88f) by Francesco Coldesina,
[Volvo 740](https://sketchfab.com/3d-models/2d44c05d36424ceb96e6da7451df782d) by Dennis Andersson,
[2018 Mercedes Benz E63 AMG S Wagon](https://sketchfab.com/3d-models/da7dc289aeee4c8590762a1218b1bc6d) by SINNIK,
[Chevrolet Damas](https://sketchfab.com/3d-models/70f8556e4b3840e7b975f0e000b54757) by own.guest,
[2013 Mercedes-Benz Splinter Passenger van](https://sketchfab.com/3d-models/ae025c380da7453a8912bec06d3557bb) by nekkantisrikar2007,
[Semi Trailer](https://sketchfab.com/3d-models/f507a422e9344e76934c5fbf06eb81d7) by NoblecatSoft and
[TIR Silver V1](https://sketchfab.com/3d-models/f1bf3bdecafa401db606548a8be2b83e) by mateusz.swierkowski.
The driver's hands (rendered only when asked for) are from [Hand Scan 5.1 Right Hand Holding Racket](https://sketchfab.com/3d-models/d71343bba2704bfab8ab024bd4b41732)
by JMU Libraries (CC-BY-4.0, also from Sketchfab), fetched by `tools/tunnel/build_scene.py` and changed (the racket taken
out, bent round the steering wheel, the forearm made longer and thicker, brown skin; mirrored for the left hand).
The sign lettering uses the Overpass font (SIL Open Font License 1.1,
`web/vendor/overpass/`) and the lyrics use Montserrat Black (the same licence,
`web/vendor/montserrat/`); see `web/vendor/NOTICES.md`.

The clips in the README (`docs/*.webp`) show short pieces of lyrics from songs released under Creative
Commons licences, recorded from the app without sound: "Code Monkey" and "Re: Your Brains" by
[Jonathan Coulton](https://www.jonathancoulton.com) (CC BY-NC), and "Discipline" and "Echoplex" from
"The Slip" by [Nine Inch Nails](https://www.nin.com) (CC BY-NC-SA 3.0 US). The album covers in them belong
to the artists. The clips `docs/tunnel.webp` and `docs/brat.webp` are shared under
CC BY-NC-SA 3.0 US too, not the GPL.
