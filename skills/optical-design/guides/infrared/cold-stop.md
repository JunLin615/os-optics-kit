# Cooled detector and pupil matching

Read the detector interface drawing. Identify the cold opening's shape, diameter, reference surfaces and position
relative to the active plane. Include the window and cold filter that actually lie in the optical path: the window
is the warm vacuum boundary in front of the cold stop, the cold filter sits inside the cold shield. A cold-shield
height dimension can use a different datum from back focal distance.

For a new cooled layout, consider a relay early. Locate the real intermediate scene image and its reimaging group.
Pupil conjugacy by itself establishes no intermediate scene image. Compare a direct layout when its length,
throughput and image-space cone suit the detector. An uncooled detector without a cold opening can go straight to
aperture, field and vignetting checks.

In a direct layout the cold stop is the aperture stop. For a centered circular opening in air, its distance CSH from
the focal plane divided by its diameter D gives the paraxial working F-number when nothing refracting lies between
them, and the entrance pupil, the stop's image through the lens, has diameter EFL / F#. By Newton's equation that
pupil lies about EFL² / CSH beyond the front focal point, so the front element grows with the field angle. An opening
wider than the cone the lens delivers leaves an annulus through which the pixel sees warm surfaces (cold-stop
efficiency below 100 %); an opening narrower than it is the stop and sets a slower F-number. Use the actual ray geometry for off-axis cones or refracting plates. The case
`cooled-mwir-imager` shows this layout with its numbers.

Check pupil location and extent against the physical opening at the relevant fields, focus settings and zoom
positions. Report useful scene rays clipped at the opening separately from directions through which the pixel sees
warm surfaces. A shielding efficiency needs its angular domain, weighting and termination of the rays. If those are
missing, report the geometric check and the outstanding inputs. An entrance-pupil diameter ratio or a power ledger
alone cannot supply that efficiency.

Use the real IDs of the Project. In `cooled-mwir-imager` the imported lens is the component `COOLED`, its cold stop
and window are the members' models `prescription-STOP` and `prescription-L5`, and the detector plane is the
observation `focal_plane`:

```sh
os-optics-kit edit project.json --describe --ids COOLED,prescription-STOP,prescription-L5,focal_plane
os-optics-kit summary run --details
```
