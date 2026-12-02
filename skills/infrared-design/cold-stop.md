# Cooled detector and pupil matching

Read the detector interface drawing. Identify the cold opening's shape, diameter, reference surfaces and position relative to the active plane. Include windows and filters that actually lie in the optical path. A cold-shield height dimension can use a different datum from back focal distance.

For a new cooled layout, consider a relay early. Locate the real intermediate scene image and its reimaging group. Pupil conjugacy by itself establishes no intermediate scene image. Compare a direct layout when its length, throughput and image-space cone suit the detector. An uncooled detector without a cold opening can go straight to aperture, field and vignetting checks.

Check pupil location and extent against the physical opening at the relevant fields, focus settings and zoom positions. For a centered circular opening in air, distance L from focal plane divided by opening diameter D approximates the working F-number when that opening defines a paraxial cone. Use the actual ray geometry for off-axis cones or refracting plates.

Report useful scene rays clipped at the opening separately from directions through which the pixel sees warm surfaces. A shielding efficiency needs its angular domain, weighting and termination of the rays. If those are missing, report the geometric check and the outstanding inputs. An entrance-pupil diameter ratio or a power ledger alone cannot supply that efficiency.

Use the real component IDs in the Project:

```sh
os-optics-kit edit project.json --describe --ids STOP,window,image_plane
os-optics-kit summary run --details
```
