# Tunnel theme: rendering the drive

`build_scene.py` builds the scene in Blender from code (tunnel, lights, the drive) and renders
the loop the Tunnel theme plays. The cars are other people's models, all CC-BY-4.0; keep the credits
in `CREDITS.md` with anything rendered from them:

- The car around the camera, in `car/`: "2018 Porsche 911 Carrera 4 GTS (detail interior)" by
  Siddharth K (`car/license.txt`).
- The traffic: nine models that `cars.py` downloads on the first run (about 160 MB, from the Objaverse
  dataset, checked against known checksums) and gets ready to drive. `--cars DIR` says where they are
  kept; the default is `tests/out/tunnel/cars/garage/`.

The output goes to `web/media/tunnel/`:

| File | What |
| --- | --- |
| `tunnel.mp4` | the 64 s loop, 1920x1080, 30 fps, H.264 |
| `track.json` | the camera for every frame, the road's centre line, the tunnel's section; the driver's head in the car for every frame, and the phone's corners |
| `matte.png` | where the cabin (dashboard, pillars) hides the road, as alpha |

There are no overhead signs in the video. The page draws them, at places decided by the lyrics, with
the camera and the road from `track.json`, so anything that moves the camera or the road needs a new
`track.json` along with the video.

## Render it

Blender 4.5 LTS with an NVIDIA GPU (OptiX), ffmpeg, and systemd to run it in the background.

```sh
tools/tunnel/render.sh start      # begin, or go on where it was
tools/tunnel/render.sh status     # how far it is, and when it will be done
tools/tunnel/render.sh stop
```

On an RTX 4060 laptop a frame takes about 6 s, so the loop's 1920 frames take about 3 and a half hours. It needs
about 3.5 GB of memory and no internet (only the very first run downloads the cars). Two renders at
once are no faster.

The frames would fill 17 GB, so the script renders 100 at a time, packs them into a nearly lossless
video, checks it, and deletes the frames: all its files together stay under 1.4 GB (`LIMIT_MB`). It can
be stopped, crash, or lose power at any moment, and goes on from the last whole frame. It keeps the
laptop awake, works on a copy of the scene so you can edit this one meanwhile, and gives up, with
the reason in `status`, if it gets no further after six tries.

The result is in `tests/out/tunnel/full/` (`OUT`): `tunnel.mp4`, the `track.json` and `matte.png` that
belong to it, and `sheet.jpg`, an overview. `CRF=21 tools/tunnel/render.sh encode` makes a smaller
video from the kept copy in a few minutes, without rendering. To use it:

```sh
cp tests/out/tunnel/full/{tunnel.mp4,track.json,matte.png} web/media/tunnel/
```

For a quick look, run the scene itself. `--render` skips frames that are already there; `--start/--end`
choose them, `--res`, `--scale` and `--samples` make it faster, and `--save scene.blend` opens the
scene in Blender:

```sh
blender -b --factory-startup -P tools/tunnel/build_scene.py -- --out OUT --render --start 400 --end 460 --scale 50
```

## The light

The lamps never change, so the light they throw on the road, kerbs, walls and ceiling is worked out
once (`bake_light`, under a minute, kept in `OUT/light.npy`) and every frame reuses it. Lighting them
anew in every frame left noise that the denoiser smeared. The walls, kerbs and ceiling show nothing
but that light, so they are free of noise after a few samples, and adaptive sampling spends the rest on
the road, the cars and the cabin, which are still lit live. Delete `light.npy` after changing the lamps or the tunnel's shape.

How dark it is, and the contrast, are in the render; the page lays nothing over it. The constants at the top
of `build_scene.py` decide it: the lamps (`LAMP_*`), the view (`LOOK`, `EXPOSURE`), and the glare (`GLARE`, and
`RED_GLARE` for the red lights alone). How hard the tail lights shine is `RUNNING` and `BRAKING`; two red
lamps behind every car (`TAIL_WATTS`) throw their light on the road.

## Why it loops

We drive 2160 m per loop at a steady speed, and the road's bends repeat every 2160 m, so after 64 s
the view is the first one again. Everything along the road (lights, lane dashes, wall panels, fans)
is spaced by a whole fraction of that. Every car we overtake (`OVERTAKES`) has a copy one loop
earlier and later, our lane changes (`OUR_LANE`) end where they began, and textures that vary along
the road are noise read on a circle. `check_traffic` stops the render if two cars come too close.

The camera is the driver's head, not a part of the car (`drive`): the car leans and knocks over bumps
on its springs, and the head sways against it, nods, and looks where the car is about to go. The
steering wheel turns into the lane changes and back, about twice as far as it really would (`STEER`),
so that you notice. `SHAKE` and `SWAY` say how much of it reaches the car, `HEAD_SHAKE` and `HEAD_SWAY`
the head: that is what moves the phone in the picture, and its seek bar has to stay easy to hit. All of it is made once for every frame of the loop, so it repeats too. The page
needs to know how the head moved (`head` in `track.json`) to keep the song on the phone and the signs
behind the dashboard.
