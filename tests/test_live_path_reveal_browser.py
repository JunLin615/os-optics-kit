"""Live's reveal uses the Engine's polylines, including folded, branching paths and non-absorbing targets."""

from __future__ import annotations

import json
import math

import pytest

from os_optics_kit.viewer.server import _engine_asset_bytes, _kit_asset_bytes
from tests.test_viewer_browser import REQUIRE_BROWSER, _live_browser_path


@pytest.fixture(scope="module")
def scene():
    executable = _live_browser_path()
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=executable, headless=True)
        try:
            page = browser.new_page(viewport={"width": 1000, "height": 600})
            page.set_content('<style>body{margin:0}</style><div id="stage" style="width:100vw;height:100vh"></div>')
            for asset in (_engine_asset_bytes("three.bundle.js"), _kit_asset_bytes("live-scene.js"),
                          _kit_asset_bytes("live-director.js")):
                page.add_script_tag(content=asset.decode())
            page.evaluate(_SCENE)
            yield page
        finally:
            browser.close()


# The chief returns to its source, then travels backwards. Its child splits at an interior vertex and
# continues past its observation. The two pupil rays reach that splitter in a different order in the child.
# An independent source starts right at the split. A weak branch lands far outside the primary bench.
_SCENE = """() => {
  const bounds = (min, max) => ({min_mm:min, max_mm:max, size_mm:max.map((v,i)=>v-min[i])});
  const plane = (id, x, y, alongY, ids, kind='OBSERVATION_PLANE') => {
    const pt = (u,v) => alongY ? [x+u,y,v] : [x,y+u,v], n = alongY ? [0,1,0] : [1,0,0];
    return {id, class:kind, facts:{position_mm:[x,y,0], footprints:ids.map(path_id=>({path_id}))},
      bounds:bounds(pt(-4,-4),pt(4,4)), meshes:[{material:'plane_observation_absorbing',
        positions:new Float32Array([pt(-4,-4),pt(4,-4),pt(4,4),pt(-4,4)].flat()),
        indices:new Uint32Array([0,1,2,0,2,3]), normals:new Float32Array([n,n,n,n].flat())}]};
  };
  const run = (points, role='PRIMARY') => ({points,role});
  const beam = (id, parent_path_id, ...runs) => ({id, runs, wavelength_nm:532, rgb:[0.3,1,0.2],
    facts:{parent_path_id,source_element_id:id==='other'?'other':'source'}});
  const doc = {bounds:bounds([-40,-20,-4],[500,250,4]), main_axis:[1,0,0],
    parts:[{id:'source',class:'SOURCE',facts:{position_mm:[0,0,0]},bounds:bounds([-1,-1,-1],[0,1,1]),meshes:[]},
      plane('A',100,125,true,['child']), plane('B',-20,0,false,['root']),
      plane('weak',500,0,false,['root']), plane('target',-35,0,false,['root'],'TARGET_PLANE'),
      plane('unknown',15,24,false,[]), plane('miss',30,24,false,['root'])],
    beams:[
      beam('leaf','child',run([[100,200,0],[0,200,0]])),
      beam('child','root',run([[100,50,0],[100,125,0],[100,200,0],[100,250,0]]),
        run([[100,50,-1],[100,125,-1]],'PUPIL'),run([[100,50,1],[100,125,1]],'PUPIL')),
      beam('other',null,run([[100,50,0],[110,50,0]],'DESIGN_AXIS')),
      beam('root',null,run([[0,0,0],[100,0,0],[100,50,0],[0,50,0],[0,0,0],[-20,0,0]]),
        run([[-20,0,0],[-35,0,0],[500,0,0]],'SECONDARY'),
        run([[0,0,1],[100,0,1],[100,50,1]],'PUPIL'),run([[0,0,-1],[30,40,-1],[100,50,-1]],'PUPIL')),
      beam('inline','root',run([[45,0,0],[45,-20,0]]))]};
  window.sample = {beam,plane,run,bounds};
  window.stage = new LiveScene.Stage(document.getElementById('stage'));
  window.model = new LiveScene.Model(stage, doc);
  stage.setModel(model);
  // Two widely separated input ports, folded in opposite directions onto a common detector.
  window.portraitDoc = {bounds:bounds([-1,-125,-4],[300,125,4]),main_axis:[1,0,0],
    parts:[plane('output',300,0,true,['other','root'])],
    beams:[beam('other',null,run([[0,-125,0],[300,-125,0],[300,0,0]])),
           beam('root',null,run([[0,125,0],[300,125,0],[300,0,0]]))]};
  // Two parallel receivers on the return legs of a folded, split beam. The mean camera axis
  // points away from them and used to leave their rims hiding the spots at the end of a follow.
  window.returnDoc = {bounds:bounds([-135,-5,-5],[315,310,5]),main_axis:[0.9526,0.3042,0],
    parts:[plane('first',-135,180,false,['root']),plane('second',-65,305,false,['child'])],
    beams:[beam('root',null,run([[0,0,0],[60,0,0],[60,70,0],[310,70,0],[310,180,0],[190,180,0],[-135,180,0]])),
           beam('child','root',run([[190,180,0],[190,305,0],[-65,305,0],[-135,305,0]]))]};
}"""


def test_folded_ribbons_measure_distance_from_the_correct_source(scene):
    # Inspect the actual GPU attributes. The final primary vertex is 400 mm from the source.
    paths = scene.evaluate("""() => Object.fromEntries(model.tracedGroups.map(g => [g.beam.id,
      g.meshes.map(m => {
        const a = m.geometry.attributes.aS, out = [];
        for (let i=0; i<a.count; i+=4) out.push(a.getX(i)*400,a.getX(i+2)*400);
        return out;
      })]))""")
    assert paths["root"][0] == pytest.approx([0, 100, 100, 150, 150, 250, 250, 300, 300, 320])
    assert paths["child"][0] == pytest.approx([150, 225, 225, 300, 300, 350])
    pupil = 50 + math.hypot(70, 10)
    assert paths["child"][1] == pytest.approx([pupil, pupil + 75, 150, 225])
    assert paths["leaf"][0] == pytest.approx([300, 400])
    assert paths["other"][0] == pytest.approx([0, 10])
    assert paths["inline"][0] == pytest.approx([45, 65])


def test_secondary_only_planes_leave_the_fit_but_targets_and_unconfirmed_planes_stay(scene):
    state = scene.evaluate("""() => {
      const preview = new LiveScene.Model(stage,{...model.doc,beams:[]},true);
      preview.computeFrame(); preview.dispose();
      return {active:[...model.activePlanes], preview:[...preview.activePlanes], image:model.image.part.id,
        planes:model.planes.map(p=>p.part.id), extent:Math.max(...model.extentPoints().map(p=>p.x)),
        folded:model.frame.folded, length:model.frame.length, far:stage.camera.far,
        schematic:model.schematicLines.length};
    }""")
    assert set(state["active"]) == set(state["planes"]) == {"A", "B", "target", "unknown", "miss"}
    assert set(state["preview"]) == set(state["active"]) | {"weak"}
    assert state["image"] == "target"  # the declared target, even without a visible primary ray
    assert state["folded"] and state["schematic"] == 0
    assert state["extent"] < 200
    assert 270 < state["length"] < 400
    assert state["far"] > 10 * state["length"]


def test_only_a_distant_sampled_miss_leaves_automatic_framing(scene):
    result = scene.evaluate("""() => {
      const {beam,plane,run,bounds}=sample;
      const view=(variant)=>{
        const parts=[plane('probe',20,0,false,[]),
          {id:'mirror',class:'MIRROR',meshes:[],bounds:bounds([-2,-2,-2],[2,2,2])}];
        if (variant==='detector') parts.push(plane('distant',20,500,false,[]));
        if (variant==='hardware') parts.push({id:'glass',class:'LENS',meshes:[],
          bounds:bounds([5,490,0],[15,510,10])});
        const path=(id,...points)=>{
          const b=beam(id,null,run([[0,0,0],...points]));
          b.facts.termination='ESCAPED'; return b;
        };
        const remote=path('remote',[10,8,0],[variant==='off-plane'?21:20,500,0]);
        if (variant==='turn') remote.runs[0].points.splice(1,0,[5,480,0]);
        if (variant==='pupil') remote.runs.push(run([[0,1,0],[20,2,0]],'PUPIL'));
        const beams=[path('near',[20,17,0]),path('hit',[20,1,0]),remote];
        const receivers=[{id:'probe',normal:[1,0,0],origin_mm:[20,0,0],
          sampled_exits:variant==='unknown'?[]:['near','hit','remote']}];
        const m=new LiveScene.Model(stage,{parts,beams,receivers,bounds:bounds([-2,-4,-4],[21,510,4])});
        m.setStyle('optical');
        const d=new LiveDirector.Camera(); d.setModel(m); d.updateFit(0);
        const home=d.fitGoal;
        d.setDirected(false,{automatic:true}); d.updateFit(0);
        const automatic=d.fitGoal;
        d.setDirected(false); d.updateFit(0);
        const wide=d.fitGoal;
        d.setDirected(true); d.updateFit(0);
        const out={home:home.center.y,wide:wide.center.y,again:d.fitGoal.center.y,still:automatic.center.y,
          length:m.frame.length,
          distance:home.D,wideDistance:wide.D,marks:m.previewCount,paths:m.tracedPaths.length,
          end:m.tracedPaths.find(p=>p.beam==='remote').points.at(-1).y};
        m.dispose(); return out;
      };
      return ['miss','unknown','off-plane','hardware','detector','turn','pupil'].map(view);
    }""")
    miss, *preserved = result
    assert miss["home"] == miss["again"] == miss["still"] == (17 - 4) / 2
    assert miss["length"] < 40 and miss["wide"] == (500 - 4) / 2
    assert miss["distance"] < miss["wideDistance"] / 5
    assert miss["marks"] == 1 and miss["paths"] == 3 and miss["end"] == 500
    for case in preserved:
        assert case["home"] == case["wide"] and case["length"] >= 500


def test_receiver_follows_a_declared_or_explicit_id_even_without_a_preview_hit(scene):
    selected = scene.evaluate("""() => {
      const {beam,plane,run,bounds} = sample;
      const parts = [plane('start',5,0,false,[]),plane('chosen',20,0,false,[]),
        plane('intercept',50,0,false,[]),plane('empty',35,10,false,[])];
      parts[1].facts.target_ids=['first','second'];
      parts[2].facts.absorbing_extent='ACTIVE_AREA';
      const beams = [beam('a',null,run([[0,0,0],[5,0,0],[20.00004,1,0],[50,0,0]])),
        beam('b',null,run([[0,0,0],[5,0,0],[20,2,0],[50,0,0]]))];
      const doc = {bounds:bounds([0,-5,-5],[50,14,5]),parts,beams,main_axis:[1,0,0]};
      function check(order) {
        const m = new LiveScene.Model(stage,{...doc,parts:order});
        const d = new LiveDirector.Camera();
        d.setModel(m); d.revealHead=1;
        const state = () => [m.image?.part.id ?? null,m.anchors().image?.toArray() ?? null,
          m.previewCount,d.imagePoint().toArray()];
        const auto = state();
        m.selectPlane('empty');
        const miss = state();
        const refused = [m.selectPlane('missing'),m.selectPreview('path','a'),m.image?.part.id];
        m.selectPlane('start');
        m.isolatePlane(true);
        const other = state(), visible = m.receivers.filter(r=>r.drawables.some(o=>o.visible)).map(r=>r.part.id);
        const follow = m.revealTarget(1.1).toArray();
        m.selectPlane(null);
        m.selectPreview('path','a');
        Object.assign(m.state,{head:1,traced:1,spot:1});
        m.update(1,0,stage.camera,stage);
        const single = state(), paths = m.tracedGroups.filter(g=>g.on).map(g=>g.beam.id);
        m.isolatePlane(false); m.selectPreview('all');
        const restored = state(), n = m.spots.length;
        m.dispose();
        return {auto,miss,refused,other,visible,follow,single,paths,restored,n};
      }
      return [check(parts),check([...parts].reverse()),check(parts.filter(p=>p.id!=='intercept'))];
    }""")
    for case in selected:
        assert case["auto"] == case["restored"] == ["chosen", [20, 1.5, 0], 2, [20, 1.5, 0]]
        assert case["miss"] == ["empty", [35, 10, 0], 0, [35, 10, 0]]
        assert case["refused"] == [False, False, "empty"]
        assert case["other"] == ["start", [5, 0, 0], 2, [5, 0, 0]]
        assert case["follow"] == pytest.approx([5, 0, 0])
        assert case["visible"] == ["start"]
        assert case["single"] == ["chosen", [20, 1, 0], 1, [20, 1, 0]]
        assert case["paths"] == ["a"]
    assert [x["n"] for x in selected] == [6, 6, 4]


def test_multiple_candidates_do_not_infer_an_image_or_lose_an_unplaced_reference(scene):
    cases = scene.evaluate("""() => {
      const {plane,bounds} = sample;
      return [false,true].map(targets => {
        const parts = [plane('image',80,0,false,[]),plane('probe',20,10,false,[]),
          {id:'fold',class:'MIRROR',facts:{},bounds:bounds([0,0,0],[2,2,2]),meshes:[]}];
        if (targets) parts.slice(0,2).forEach(p=>p.facts.target_ids=['measure_'+p.id]);
        const m = new LiveScene.Model(stage,{identity:{geometry_preview_only:true},
          parts,beams:[],bounds:bounds([0,-4,-4],[80,14,4])});
        const camera = new LiveDirector.Camera();
        camera.setModel(m);
        const before = [m.image,m.anchors().image,m.sensors.length,camera.imagePoint()];
        m.selectPlane('probe');
        const after = [m.anchors().image.toArray(),m.planeOutline.visible,m.previewCount,m.hasTraced()];
        m.selectPlane(null);
        const reset = [m.image,m.anchors().image,m.planeOutline.visible];
        m.dispose();
        return {before,after,reset};
      });
    }""")
    assert [x["before"] for x in cases] == [[None, None, 0, None], [None, None, 2, None]]
    for case in cases:
        assert case["after"] == [[20, 10, 0], True, 0, False]
        assert case["reset"] == [None, None, False]


def test_preview_does_not_admit_a_coplanar_vertex_outside_a_rotated_rectangle(scene):
    view = scene.evaluate("""() => {
      const {plane,beam,run,bounds} = sample;
      const p = plane('aperture',10,0,false,[]);
      p.bounds = bounds([10,-5,-5],[10,5,5]);
      p.meshes[0].positions = new Float32Array([10,0,-5, 10,5,0, 10,0,5, 10,-5,0]);
      const beams = [beam('inside',null,run([[0,0,0],[10,1,-2],[10,1,-2],[18,0,0],[10,1,-2]])),
        beam('outside',null,run([[0,0,0],[10,4,4]]))];
      const m = new LiveScene.Model(stage,{bounds:bounds([0,-5,-5],[10,5,5]),parts:[p],beams});
      const marks=[m.image.part.id,m.anchors().image.toArray(),[...m.previewBeams],m.previewCount];
      m.dispose(); return marks;
    }""")
    assert view == ["aperture", [10, 1, -2], ["inside"], 2]


def test_right_angle_prism_folds_even_when_both_legs_project_forward(scene):
    flags = scene.evaluate("""() => {
      const classify = (axis, runs) => {
        const doc={...model.doc,main_axis:axis,beams:[{id:'test',runs}]};
        const m=new LiveScene.Model(stage,doc,true);
        m.computeFrame(); m.dispose();
        return m.frame.folded;
      };
      // A repeated vertex at the internal reflection must not hide the turn. The last two checks are
      // independent, oblique field inputs and a sharply bent marginal ray on a straight primary bench.
      const prism=[[5,-15,5],[5,0,5],[5,5,5],[5,5,5],[0,5,5],[-15,5,5]];
      const oblique=[{role:'PRIMARY',points:[[-50,0,70],[0,0,0],[50,0,-35]]},
                     {role:'PRIMARY',points:[[-50,0,-70],[0,0,0],[50,0,35]]}];
      return [classify([-0.7071,0.7071,0],[{role:'PRIMARY',points:prism}]),
              classify([-0.7071,0.7071,0],[{role:'DESIGN_AXIS',points:prism}]),
              classify([1,0,0],oblique),
              classify([1,0,0],[...oblique,{role:'PUPIL',points:prism}])];
    }""")
    assert flags == [True, True, False, False]


def test_each_observation_lights_only_after_its_own_arrival(scene):
    result = scene.evaluate("""() => {
      const frames=[0.5,0.65,0.85,0].map(head=>{
        Object.assign(model.state,{traced:1,head,spot:0});
        model.update(0,0,stage.camera,stage);
        return ['A','B'].map(id=>{
          const sensor=model.sensors.find(s=>s.part.id===id), i=model.spots.findIndex(s=>s.sensor===id);
          return [sensor.uniforms.uSpotLevel.value[0], model.spotSignal.getW(i*4)];
        }).flat();
      });
      return {frames,spots:model.spots.map(s=>[s.sensor,s.arrival*400,s.center.toArray()])};
    }""")
    assert result["spots"] == [["A", 225, [100, 125, 0]], ["B", 320, [-20, 0, 0]]]
    assert result["frames"] == [[0, 0, 0, 0], [1, 1, 0, 0], [1, 1, 1, 1], [0, 0, 0, 0]]


def test_sparks_use_the_incident_leg_and_cannot_outrun_the_head(scene):
    points = scene.evaluate("""() => {
      const path=model.tracedPaths.find(p=>p.s[0]===150/400);
      return [50,120,200,280].map(distance=>{
        Object.assign(model.state,{traced:1,head:0.6});
        model.comets=[{path,traced:true,end:350/400,u:distance/400,v:0,delay:0}];
        model.update(0,0,stage.camera,stage);
        return Array.from(model.cometGeo.attributes.position.array.slice(0,3));
      });
    }""")
    assert points[:3] == [[50, 0, 0], [100, 20, 0], [100, 100, 0]]
    assert points[3][2] < -1000


def test_director_keeps_moving_through_folds_and_resumes_after_a_drag(scene):
    stats = scene.evaluate("""() => {
      const d=new LiveDirector.Camera();
      d.now=100; d.setModel(model); d.update(100); d.update(103); d.onResult(false);
      const t0=d.reveal.t0, duration=d.reveal.dur;
      let last=d.pose.target.clone(), maxStep=0, minSpeed=1, maxSpeed=0, prev=0;
      for(let i=0;i<=300;i++) {
        const p=d.update(t0+duration*i/300);
        maxStep=Math.max(maxStep,p.target.distanceTo(last)/model.frame.length);
        if(i>=60&&i<=240){ minSpeed=Math.min(minSpeed,d.revealHead-prev); maxSpeed=Math.max(maxSpeed,d.revealHead-prev); }
        last=p.target;prev=d.revealHead;
      }
      const drag=new LiveDirector.Camera();
      drag.now=100; drag.setModel(model); drag.update(100); drag.update(103); drag.onResult(false); drag.userActive(true);
      drag.update(104); drag.userActive(false); drag.update(110);
      return {maxStep,minSpeed,maxSpeed,kind:drag.shot.kind,head:drag.revealHead};
    }""")
    assert 0 < stats["maxStep"] < 0.025
    assert stats["minSpeed"] == pytest.approx(stats["maxSpeed"])
    assert stats["minSpeed"] > 0
    assert stats["kind"] == "image" and stats["head"] == 1.2


def test_held_view_leaves_the_camera_alone_and_hands_a_result_over(scene):
    """On hold the director gives no pose at all, whichever direction is chosen; a result still lights in place and is
    handed to the page. Releasing eases from the held pose to HOME, directed or fixed wide."""
    runs = scene.evaluate("""() => [true, false].map(directed => {
      const d = new LiveDirector.Camera(), handed = [];
      d.onReturnHome = r => handed.push(r);
      d.now = 100; d.setModel(model); if (!directed) d.setDirected(false); d.update(100); d.update(103);
      const home = d.pose, eye = home.eye.clone().multiplyScalar(0.5), target = home.target.clone().addScalar(3);
      d.userActive(true); d.observe(eye, target, home.fov); d.userActive(false);
      d.setHeld(true);
      let poses = 0;
      for (let t = 103; t < 140; t += 0.25) if (d.update(t)) poses++;
      d.onResult(false);
      const light = [];
      for (let t = 140; t < 180; t += 0.25) { if (d.update(t)) poses++; light.push(d.revealHead); }
      const layoutK = d.layoutK, busy = d.isBusy(180);
      d.setHeld(false);
      const first = d.update(d.now), off = first.eye.distanceTo(eye) + first.target.distanceTo(target);
      for (let t = 180; t <= 183; t += 0.25) d.update(t);
      const back = d.shot.pose(0);
      return {poses, handed, start: light[0], end: light[light.length - 1], layoutK, busy, off,
              kind: d.shot.kind, home: d.pose.eye.distanceTo(back.eye), directed: d.directed};
    })""")
    for run, directed in zip(runs, (True, False)):
        assert run["poses"] == 0 and run["handed"] == ["result"], run
        assert run["start"] < 0.1 and run["end"] == 1.2 and run["layoutK"] == 0 and not run["busy"], run
        assert run["off"] < 1e-9 and run["home"] < 1e-9 and run["kind"] == "home", run
        assert run["directed"] is directed


def test_portrait_follow_keeps_both_arriving_fronts_in_frame(scene):
    original = scene.viewport_size
    try:
        scene.set_viewport_size({"width": 390, "height": 844})
        sample = scene.evaluate("""() => {
          stage.resize();
          const d=new LiveDirector.Camera(), cam=stage.camera;
          const portrait=new LiveScene.Model(stage,portraitDoc);
          stage.setModel(portrait);
          d.setSafeRect({x0:0.03,x1:0.97,y0:0.03,y1:0.97});
          d.now=100; d.setModel(portrait); d.update(100); d.update(103); d.onResult(false);
          const t0=d.reveal.t0, duration=d.reveal.dur;
          let samples=0, offscreen=0;
          for(let i=0;i<140;i++) {
            const pose=d.update(t0+duration*i/140), head=d.revealHead;
            cam.position.copy(pose.eye); cam.up.copy(portrait.frame.lift); cam.fov=pose.fov;
            cam.lookAt(pose.target); cam.updateProjectionMatrix();
            for (const {points,s,lastHit} of portrait.followPaths) {
              if(head<s[0] || head>lastHit) continue;
              let j=0;
              while(j+2<s.length && s[j+1]<head) j++;
              const p=points[j].clone().lerp(points[j+1],(head-s[j])/(s[j+1]-s[j]));
              if(!stage.toScreen(p).visible) offscreen++;
              samples++;
            }
          }
          stage.setModel(model); portrait.dispose();
          return {samples,offscreen};
        }""")
        assert sample["samples"] > 100
        assert sample["offscreen"] == 0
    finally:
        scene.set_viewport_size(original)
        scene.evaluate("stage.resize()")


@pytest.mark.parametrize("width,height", [(1280, 720), (390, 844)])
def test_returning_beams_keep_both_receiver_faces_visible(scene, width, height):
    original = scene.viewport_size
    try:
        scene.set_viewport_size({"width": width, "height": height})
        result = scene.evaluate("""() => {
          stage.resize();
          const m=new LiveScene.Model(stage,returnDoc), cam=stage.camera;
          stage.setModel(m);
          const coverage=[false,true].map(directed=>{
            const d=new LiveDirector.Camera();
            d.directed=directed;
            d.setSafeRect({x0:0.02,x1:0.98,y0:0.02,y1:0.98});
            d.now=100; d.setModel(m); d.update(100); d.update(103); d.onResult(false);
            const start=d.reveal.t0, end=start+d.reveal.dur+2.5;
            let minFacing=1, samples=0, hidden=0;
            for(let t=start; t<end; t+=1/30){
              const pose=d.update(t);
              cam.position.copy(pose.eye); cam.up.copy(m.frame.lift); cam.fov=pose.fov;
              cam.lookAt(pose.target); cam.updateProjectionMatrix();
              for(const sensor of m.sensors) for(const hit of sensor.spots) {
                if(d.revealHead<hit.arrival) continue;
                const view=pose.eye.clone().sub(hit.center).normalize();
                minFacing=Math.min(minFacing,Math.abs(view.dot(sensor.normal)));
                if(!stage.toScreen(hit.center).visible)hidden++;
                samples++;
              }
            }
            return {minFacing,samples,hidden};
          });
          const unchanged=new LiveScene.Model(stage,portraitDoc);
          const ordinary=new LiveDirector.Camera(); ordinary.setModel(unchanged);
          stage.setModel(model); m.dispose(); unchanged.dispose();
          return {coverage,ordinary:ordinary.receiverTurn};
        }""")
        for shot in result["coverage"]:
            assert shot["samples"] > 100
            assert shot["minFacing"] > 0.3
            assert shot["hidden"] == 0
        assert result["ordinary"] == 0
    finally:
        scene.set_viewport_size(original)
        scene.evaluate("stage.resize()")


def test_independent_wavelengths_share_only_the_coincident_leg_and_wait_for_the_last_front(scene):
    info = scene.evaluate("""() => {
      const {beam,plane,run,bounds}=sample;
      const ray=(id,src,nm,rgb,points) => ({...beam(id,null,run(points)),rgb,wavelength_nm:nm,
        facts:{source_element_id:src}});
      const a=[[0,0,0],[30,0,0],[60,0,0],[100,0,0]], b=[[30,-30,0],...a.slice(1)];
      const beams=[ray('green','g',520,[0,1,0],a),ray('red','r',640,[1,0,0],b),
        ray('red-copy','r',640,[1,0,0],b), ray('blue','b',450,[0,0,1],[[60,100,0],...a.slice(2)])];
      const sensor=plane('output',100,0,false,beams.map(x=>x.id));
      const doc={bounds:bounds([-2,-30,-4],[110,105,4]),parts:[sensor],beams,main_axis:[1,0,0]};
      const before=JSON.stringify(doc);
      const m=new LiveScene.Model(stage,doc), hits=m.sensors[0], u=hits.uniforms;
      const g=m.tracedGroups[0].meshes[0].geometry.attributes;
      const stamp=i=>[g.aStack.getX(i),g.aStack.getY(i),g.aStack.getZ(i),g.aStack.getW(i),
        g.aStation.getY(i)];
      const at=head=>{
        Object.assign(m.state,{spot:head>1?1:0,head,traced:1});
        m.update(0,0,stage.camera,stage);
        return {color:u.uSpotCol.value[0].toArray(), level:u.uSpotLevel.value[0],
          sum:m.spots.reduce((n,s,i)=>n+m.spotSignal.getW(4*i),0)};
      };
      const result={separate:stamp(0),pair:stamp(4),three:stamp(8),end:stamp(10),
        reports:m.spots.length, marks:hits.marks.length, ribbons:m.tracedGroups.map(b=>b.meshes.length),
        before:at(0.5), greenAndRed:at(0.85), all:at(1.15), same:before===JSON.stringify(doc)};
      m.dispose();
      return result;
    }""")
    assert info["same"] and info["reports"] == 4 and info["marks"] == 1
    assert info["ribbons"] == [1, 1, 0, 1]
    assert info["separate"] == [0, 0, 0, 1, 0]
    assert info["pair"] == pytest.approx([1, 1, 0, 0.5, 30 / 140])
    assert info["three"] == pytest.approx([1, 1, 1, 1 / 3, 100 / 140])
    assert info["end"][-1] == 1
    assert info["before"]["level"] == 0
    assert info["greenAndRed"]["color"] == pytest.approx([1, 1, 0.14])
    # At the last arrival the director normally supplies the final spot level.
    assert info["greenAndRed"]["sum"] == pytest.approx(1)
    assert info["all"]["color"] == pytest.approx([1, 1, 1])
    assert info["all"]["sum"] == pytest.approx(1)


def test_preview_defers_only_unassigned_virtual_receivers_then_hands_over_the_light(scene):
    info = scene.evaluate("""() => {
      const {beam,plane,run,bounds}=sample;
      const src=model.doc.parts[0], mirror={...src,id:'fold',class:'MIRROR'};
      const items=[plane('one',10,0,false,[]),plane('two',20,0,false,[]),
        plane('aim',30,0,false,[]),plane('device',40,0,false,[])];
      items[2].facts.target_ids=['task']; items[3].sku='receiver';
      const doc={bounds:bounds([-4,-4,-4],[50,4,4]), main_axis:[1,0,0], parts:[src,mirror,...items],
        beams:[],identity:{geometry_preview_only:true,project_hash:'same'}};
      const waiting=new LiveScene.Model(stage,doc);
      const solo=new LiveScene.Model(stage,{...doc,parts:[src,mirror,items[0]]});
      const measured=items.map(p=>({...p,facts:{...p.facts,footprints:[{path_id:'q'}]}}));
      const final=new LiveScene.Model(stage,{...doc,identity:{project_hash:'same'},parts:[src,mirror,...measured],
        beams:[beam('q',null,run([[0,0,0],[10,0,0]]),run([[10,0,0],[20,0,0],[30,0,0],[40,0,0]],'SECONDARY'))]});
      waiting.state.schem=0.73;
      stage.setModel(waiting); stage.setModel(final);
      const fade=final.receiverFade.value;
      final.update(0.2,0.2,stage.camera,stage);
      const mid=final.receiverFade.value;
      final.update(0.5,0.3,stage.camera,stage);
      const result={solo:solo.sensors.map(s=>s.part.id), waiting:waiting.sensors.map(s=>s.part.id),
        final:final.sensors.map(s=>s.part.id), fade,mid,complete:final.receiverFade.value, light:final.state.schem};
      stage.setModel(model);
      [waiting,solo,final].forEach(m=>m.dispose());
      return result;
    }""")
    assert info["solo"] == ["one"]
    assert info["waiting"] == ["aim", "device"]
    assert info["final"] == ["one", "aim", "device"]
    assert info["fade"] == 0 < info["mid"] < info["complete"] == 1
    assert info["light"] == 0.73


def test_through_target_and_free_extension_do_not_occlude_the_beam(scene):
    result = scene.evaluate("""() => {
      const {plane,beam,run,bounds}=sample;
      const make=(x,id)=>{const p=plane(id,x,0,false,['go'],'TARGET_PLANE');
        p.facts.absorbing_extent='NONE';return p};
      const b=beam('go',null,run([[0,0,0],[10,0,0],[20,0,0],[30,0,0]]));
      b.facts.termination='ESCAPED';
      const m=new LiveScene.Model(stage,{bounds:bounds([-1,-4,-4],[31,4,4]),main_axis:[1,0,0],
        parts:[make(20,'end'),make(10,'mid')],beams:[b]});
      const g=m.tracedGroups[0].meshes[0], a=g.geometry.attributes.aStation;
      const probes=m.sensors.map(s=>[s.part.id,s.uniforms.uProbe.value]);
      m.state.traced=0;m.update(0,0,stage.camera,stage);
      const hidden=!g.visible;
      m.state.traced=1;m.update(0,0,stage.camera,stage);
      const result={probes,hidden,visible:g.visible,terminal:[a.getZ(6),a.getZ(8),a.getZ(10)]};
      m.dispose();return result;
    }""")
    assert result["probes"] == [["end", 0], ["mid", 1]]
    assert result["hidden"] and result["visible"]
    assert result["terminal"] == [0, 0, 1]


def test_projected_reflection_closes_the_outer_corner_but_stops_at_the_face(scene):
    # A 90° reflection on X+Y=0. A camera above the bench sees a rounded joint;
    # one looking parallel to the face must see no beam in the X+Y>0 half-space.
    result = scene.evaluate("""() => {
      if (stage.noGL) return null;
      const {beam,run,bounds}=sample, cam=stage.camera, old=cam.clone(), original=stage.model;
      const gl=stage.renderer.getContext(), pixel=new Uint8Array(4);
      const pixelAt=(x,y)=>{
        gl.readPixels(gl.drawingBufferWidth/2+x,gl.drawingBufferHeight/2+y,1,1,gl.RGBA,gl.UNSIGNED_BYTE,pixel);
        return pixel[1];
      };
      const rays=Array.from({length:13},(_,i)=>{
        const a=i*Math.PI/6, x=i?Math.cos(a):0, z=i?Math.sin(a):0;
        return run([[x,-15,z],[x,-x,z],[-15,-x,z]],i?'PUPIL':'PRIMARY');
      });
      const check=(split)=>{
        // A renderer can also receive the incoming and reflected runs in separate beams
        // with a repeated terminal point. The continuation must use the same seam.
        const half=(a,b)=>rays.map(r=>run([r.points[a],r.points[1],r.points[b]],r.role));
        const beams=split?[beam('a',null,...half(0,1)),beam('b','a',...half(1,2))]:[beam('a',null,...rays)];
        const m=new LiveScene.Model(stage,{bounds:bounds([-16,-16,-2],[2,2,2]),main_axis:[0,1,0],parts:[],beams});
        try {
          stage.setModel(m);
          const light=new Set(m.tracedGroups.flatMap(g=>g.meshes));
          m.group.children.forEach(o=>o.visible=light.has(o));
          cam.up.set(0,0,1);cam.fov=30;cam.updateProjectionMatrix();
          const gain=(eye,x,y)=>{
            cam.position.set(...eye);cam.lookAt(0,0,0);
            Object.assign(m.state,{traced:0,head:1.2});stage.render(6,0);
            const off=pixelAt(x,y);
            m.state.traced=1;stage.render(6,0);
            return Math.abs(pixelAt(x,y)-off);
          };
          return [gain([25,0,25],7,-7),gain([25,-25,12],7,0)];
        } finally { stage.setModel(original);cam.copy(old);m.dispose(); }
      };
      return [check(false),check(true)];
    }""")
    if result is None:
        if REQUIRE_BROWSER:
            pytest.fail("the projected reflection needs WebGL")
        pytest.skip("the projected reflection needs WebGL")
    for corner, behind in result:
        assert corner > 8
        assert behind < 4


def test_appearance_data_is_bounded_and_changes_uniforms_without_rebuilding(scene):
    from scripts.check_repo import APPEARANCE_LIMITS

    profile = json.loads(_kit_asset_bytes("live-appearance.json"))
    result = scene.evaluate("""profile => {
      const limits=LiveScene.appearanceControls, same=stage.model, camera=stage.camera;
      if (!stage.setAppearance(profile)) throw new Error('Packaged appearance rejected');
      const saved=JSON.stringify(stage.appearance), controls=Object.keys(limits);
      const reject=mutate=>{
        const p=structuredClone(profile);
        mutate(p);
        return !stage.setAppearance(p) && JSON.stringify(stage.appearance)===saved;
      };
      const rejected=reject(p=>p.version=2) && reject(p=>delete p.dark.axis) &&
        reject(p=>p.light.extra=1) && reject(p=>p.dark.body=NaN) && reject(p=>p.light.axis='1') &&
        controls.every(k=>reject(p=>p.dark[k]=limits[k][0]-0.01) && reject(p=>p.light[k]=limits[k][1]+0.01));
      const p=structuredClone(profile);
      p.dark.axis=0.47; p.light.axis=0.61;
      if (!stage.setAppearance(p)) throw new Error('Valid edit rejected');
      p.dark.axis=1;
      const stable=stage.model===same && stage.camera===camera && stage.U.uLines.value.x===0.47 &&
        stage.appearance.dark.axis===0.47;
      stage.setAppearance(profile);
      return {rejected,stable,limits};
    }""", profile)
    assert result["rejected"] and result["stable"]
    assert {key: tuple(bounds[:2]) for key, bounds in result["limits"].items()} == APPEARANCE_LIMITS


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_appearance_pixels_converge_between_surfaces_and_survive_an_eye_plane_crossing(scene, theme):
    """Small synthetic benchmarks, using the shipped profile without a catalog, a font or a screenshot baseline."""
    page = scene.context.browser.new_page(viewport={"width": 800, "height": 480}, device_scale_factor=1)
    try:
        page.set_content(f'<html data-os-optics-theme="{theme}"><body><div id="stage"></div></body></html>')
        page.add_style_tag(content=_kit_asset_bytes("live.css").decode())
        page.add_style_tag(content="html,body,#stage{margin:0;width:100vw;height:100vh;display:block}")
        for asset in (_engine_asset_bytes("three.bundle.js"), _kit_asset_bytes("live-theme.js"),
                      _kit_asset_bytes("live-scene.js")):
            page.add_script_tag(content=asset.decode())
        page.evaluate(_SCENE)
        if page.evaluate("!!stage.noGL") and not REQUIRE_BROWSER:
            pytest.skip("beam pixels need WebGL")
        readings = page.evaluate("""profile => {
          if (stage.noGL || !stage.setAppearance(profile)) throw new Error('WebGL stage or profile is unavailable');
          const {beam,run,bounds}=sample,cam=stage.camera,gl=stage.renderer.getContext();
          const width=gl.drawingBufferWidth,height=gl.drawingBufferHeight;
          const check=crossing=>{
            const rays=Array.from({length:13},(_,i)=>{
              const theta=i*Math.PI/6, r=i ? (crossing ? 0.025 : 1) : 0;
              const y=r*Math.cos(theta), z=r*Math.sin(theta);
              return run([[-8,y,z],[8,-y,-z]],i?'PUPIL':'PRIMARY');
            });
            const m=new LiveScene.Model(stage,{bounds:bounds([-9,-2,-2],[9,2,2]),main_axis:[1,0,0],
              parts:[],beams:[beam('a',null,...rays)]});
            stage.setModel(m);
            // Isolate the continuous envelope. A cloud of separate pupil rays can mask a flat ribbon.
            const main=m.tracedGroups[0].meshes[0];
            m.group.children.forEach(o=>o.visible=o===main);
            cam.up.set(0,0,1); cam.fov=30; cam.updateProjectionMatrix();
            if (crossing) { cam.position.set(-6,-2,0); cam.lookAt(4,0,0); }
            else { cam.position.set(0,-22,0); cam.lookAt(0,0,0); }
            const scan=traced=>{
              Object.assign(m.state,{traced,head:1.2}); stage.render(7,0);
              const pixels=new Uint8Array(width*height*4);
              gl.readPixels(0,0,width,height,gl.RGBA,gl.UNSIGNED_BYTE,pixels);
              return pixels;
            };
            const before=scan(0),after=scan(1);
            function profileAt(dx) {
              let peak=0, energy=0, far=0, moment=0;
              for(let y=-64;y<64;y++) {
                const i=((height/2+y)*width+width/2+dx)*4;
                let diff=0;
                for(let k=0;k<3;k++) diff=Math.max(diff,Math.abs(after[i+k]-before[i+k]));
                if (diff<3) continue;
                peak=Math.max(peak,diff);energy+=diff;
                moment+=diff*(y+.5)*(y+.5);
                if (Math.abs(y+.5)>12) far=Math.max(far,diff);
              }
              return {peak,far,rms:Math.sqrt(moment/Math.max(energy,1))};
            }
            const data=[-190,0,30,190].map(profileAt);
            stage.setModel(model);m.dispose();
            return data;
          };
          return {paper:stage.paper(),bend:check(false),near:check(true)};
        }""", json.loads(_kit_asset_bytes("live-appearance.json")))
        assert readings["paper"] == (theme == "light")
        left, waist, _, right = readings["bend"]
        assert waist["peak"] > 35, readings
        assert min(left["rms"], right["rms"]) > 3 * waist["rms"], readings
        assert max(left["rms"], right["rms"]) < 1.35 * min(left["rms"], right["rms"]), readings
        for column in readings["near"][:3]:
            assert column["peak"] > 25 and column["far"] < 6, readings
    finally:
        page.close()
