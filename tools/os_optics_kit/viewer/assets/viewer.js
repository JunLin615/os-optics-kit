(function () {
  "use strict";

  // Shown inside the Live page's Inspect overlay (live-inspect.js: this page in a same-origin frame of the Live page),
  // the page takes the Live page's theme and language as its host's before its first labels, shows a "Back to Live"
  // control and makes Escape close the overlay (the Live page underneath was never left). Elsewhere: null.
  var inspectHost = (function () {
    try {
      var host = window.parent !== window ? window.parent.OSOpticsInspect : null;
      if (!host || window.parent.location.origin !== window.location.origin || !host.owns(window.frameElement)) {
        return null;
      }
      var prefs = host.prefs();
      if (window.OSOPrefs) {
        window.OSOPrefs.theme.host(prefs.theme);
        window.OSOPrefs.locale.host(prefs.locale);
      }
      return host;
    } catch (_e) {
      return null;   // another origin's frame, or no Live page around this one
    }
  })();

  var displayedSnapshot = null;
  var displayedSnapshotId = null;
  var stagingSnapshot = null;
  var queuedSnapshot = null;
  var latestStatusEnvelope = null;
  var latestSeenStateSeq = -1;
  var liveState = "connecting";
  var activeFrameSlot = "a";
  var transitionToken = 0;
  var pendingPollTimer = null;
  var retryFetchTimer = null;
  // Scene frames abandoned in a row without a commit (refused, failed to start or failed to load). Each fresh retry
  // waits longer, up to RETRY_MAX_MS, so a failure that persists never spins; a commit resets the count.
  var abandonedFrames = 0;
  var RETRY_BASE_MS = 200;
  var RETRY_MAX_MS = 5000;
  // The viewer process the page follows (server.instance_id of /api/snapshot) and the ones it has left behind.
  var serverInstanceId = null;
  var retiredServerInstances = {};
  // /api/snapshot reads: the last one issued, the newest one answered, failures in a row and the pending retry.
  var snapshotRequestSeq = 0;
  var snapshotAnsweredSeq = 0;
  var snapshotFailures = 0;
  var snapshotRetryTimer = null;
  var eventsOpen = false;
  // The audit page of one live stream (/audit?stream=ID) reads that stream's session from the same endpoints; that of
  // one design-tree node (/audit?node=ID, view --tree) reads the node's pinned view (run, archived evidence or preview).
  var streamQuery = (function () {
    try {
      var params = new URLSearchParams(window.location.search);
      var node = params.get("node");
      if (node) {
        // A scoped Inspect link (scope, design, session, lineage) keeps its scope for the page's own reads.
        var query = "?node=" + encodeURIComponent(node);
        ["scope", "design", "session", "lineage"].forEach(function (key) {
          params.getAll(key).forEach(function (value) {
            query += "&" + key + "=" + encodeURIComponent(value);
          });
        });
        return query;
      }
      var id = params.get("stream");
      return id ? "?stream=" + encodeURIComponent(id) : "";
    } catch (_e) {
      return "";
    }
  })();

  var CHANNEL_COLORS = {
    DETECTED: "#0d8a5f",
    ABSORBED: "#2563eb",
    OUTSIDE_ACTIVE_AREA: "#d97706",
    ESCAPED: "#64748b",
    PATH_LIMIT: "#dc2626",
    STEP_LIMIT: "#b91c1c",
    INTERACTION_LIMIT: "#ea580c",
    TRUNCATED: "#e11d48",
    LOSS: "#7c3aed",
    SCATTERED: "#0891b2"
  };
  var FALLBACK_COLORS = ["#0891b2", "#7c3aed", "#db2777", "#65a30d", "#4f46e5", "#0284c7"];

  var STRINGS = {
    en: {
      appTitle: "OS Optics Local Viewer",
      backToLive: "Back to Live",
      backToLiveTitle: "Back to Live (Esc)",
      figure: "Figure",
      figureReady: "Create a figure from the displayed result",
      figureWaiting: "A computed result is required to create a figure",
      themeLabel: "Appearance",
      themeSystem: "System",
      themeLight: "Light",
      themeDark: "Dark",
      langLabel: "Language",
      readOnly: "Read-only",
      liveConnected: "Live",
      liveConnecting: "Connecting",
      liveReconnecting: "Reconnecting",
      livePolling: "Polling",
      liveDisconnected: "Disconnected",
      modeComputed: "Computed Result",
      modePreview: "Geometry Preview · Not Computed",
      modeStale: "Stale Run · Project Updated",
      modeNone: "Waiting for Valid Input",
      geomOnlyBadge: "Geometry Only",
      schematicBadge: "Schematic Parts",
      sceneTitle: "Optical Path & Traced Rays",
      updating3d: "Syncing 3D scene…",
      updatingRev: "Syncing Rev #{rev}…",
      execTitle: "Result Status",
      powerTitle: "Power Ledger",
      targetsTitle: "Target Assessments",
      powerScope: "The targets cover power only. Image quality and stray light are separate checks.",
      powerMet: "{n} power targets met",
      quantitiesTitle: "Observation Planes",
      branchesTitle: "Traced Branches",
      detailsTitle: "Snapshot & Source Details",
      partsUnit: "parts",
      branchesUnit: "branches",
      drawableRaysUnit: "drawable rays",
      crossingsUnit: "plane crossings",
      summaryRaysTag: "summary ray data",
      noRaysPreview: "Geometry preview — no traced rays",
      kpiExecution: "Execution",
      kpiRequirements: "Requirements",
      kpiIntegrity: "Integrity & Freshness",
      notComputed: "Not computed",
      completeLabel: "Complete",
      partialLabel: "Partial",
      partialSub: "Budget reached",
      failedLabel: "Failed",
      notRecorded: "Not recorded",
      targetsCountSub: "{n} targets",
      inScope: "In model scope",
      outOfScope: "Out of model scope",
      consistent: "Consistent",
      integrityFailed: "Hash mismatch",
      notChecked: "Not checked",
      freshCurrent: "Current",
      freshHistorical: "Historical",
      freshUndetermined: "Undetermined",
      freshRunOnly: "Run only",
      freshNoRun: "No saved run",
      conservedYes: "Power conserved",
      conservedNo: "Residual outside tolerance",
      totalInput: "Total Input Power",
      residualPower: "Power Residual",
      colChannel: "Channel",
      colPower: "Power",
      colShare: "Share",
      colElement: "Element",
      colTarget: "Target",
      colAssessment: "Assessment",
      colValue: "Measured / Bounds",
      colPlane: "Plane",
      colState: "State",
      colTotalPower: "Total Power",
      colCompleteness: "Completeness",
      colBranch: "Branch",
      colOrigin: "Origin",
      colWavelength: "Wavelength",
      colFinalPower: "Final Power",
      colTermination: "Termination",
      byElementSummary: "Power breakdown by element",
      noTargets: "No targets declared in this Project.",
      noQuantities: "No observation planes declared.",
      noBranchesComputed: "No traced branches recorded.",
      noBranchesPreview: "No ray tracing has been run for this view.",
      powerUnavailableNoRun: "No saved run is attached to this Project. Showing nominal geometry only — this is not a computed optical result.",
      powerUnavailableStale: "The attached run belongs to an earlier Project revision. Old power figures and rays are withheld so outdated evidence is never mixed with the updated geometry.",
      powerUnavailableConfigNotInRun: "The selected configuration is declared in the Project but was not recorded in the attached run. Showing this configuration's geometry preview only.",
      powerUnavailableOther: "Power ledger is unavailable for this snapshot.",
      tryEvaluateHint: "To run a one-shot local calculation without editing your Project file:",
      waitingTag: "Waiting",
      errorTag: "Error",
      waitingHolding: "Input is incomplete or failed verification — holding last verified snapshot (Rev #{rev}) so geometry and numbers stay consistent. Updates automatically once valid files settle.",
      cannotShow: "{message}",
      waitingIntegrityHolding: "Run files failed manifest integrity check (incomplete or mixed write) — holding last verified snapshot (Rev #{rev}). Updates automatically once valid files settle.",
      exhaustedBudgets: "Compute budget reached: {list}. Bounded or indeterminate values reflect untraced power.",
      validationProblems: "Project validation reported {count} issue(s). Expand Snapshot & Source Details to inspect.",
      historicalTitle: "Withheld Historical Run Reference",
      historicalReasons: "Reasons",
      problemsTitle: "Project Validation Problems",
      detailInputPath: "Input path",
      detailProjectPath: "Project file",
      detailRunDir: "Run directory",
      detailRootRunDir: "Root run directory",
      detailConfig: "Configuration",
      detailSnapshotId: "Snapshot ID",
      detailProjectHash: "Project hash",
      detailRootProjectHash: "Root project hash",
      detailInputHash: "Engine input hash",
      detailResultHash: "Result hash",
      detailSceneHash: "Scene hash",
      detailRayDataMode: "Ray data",
      detailGeometrySources: "Geometry sources",
      detailSchematicParts: "Schematic parts",
      detailPlaceholderParts: "View placeholders",
      detailVersions: "Versions",
      detailConversation: "Recorded conversation",
      noRecordedConversation: "No recorded conversation",
      thisConversation: "this conversation",
      otherConversation: "another conversation",
      detailEvalMode: "Evaluation mode",
      evalModeNone: "Direct read-only input",
      evalModeTemp: "Explicit one-shot --evaluate (temp dir, input untouched)",
      completeTag: "Complete",
      boundedTag: "Bounded",
      incompleteTag: "Incomplete",
      uncomputedTag: "Uncomputed",
      upperBoundFmt: "≤ {val}",
      lowerBoundFmt: "≥ {val}",
      untracedFmt: "untraced diagnostic {val}",
      unknownFateFmt: "unknown fate {val}",
      crossingsFmt: "probe crossings {val}",
      primaryOrigin: "Primary beam",
      origins: {
        beam_splitter_reflection: "Beamsplitter reflection",
        beam_splitter_transmission: "Beamsplitter transmission",
        reflection: "Reflection",
        transmission: "Transmission",
        diffraction: "Diffraction"
      },
      noticeTagInfo: "Info",
      noticeTagWarn: "Notice",
      noticeTagErr: "Error",
      channels: {
        DETECTED: "Detected",
        ABSORBED: "Absorbed",
        OUTSIDE_ACTIVE_AREA: "Outside active area",
        OUTSIDE_ACCEPTANCE: "Outside the detector's acceptance angle",
        ESCAPED: "Escaped",
        CLIPPED: "Stopped by a mount or an obstruction",
        APERTURE_TRUNCATION: "Cut off by an aperture",
        UNTRACED_REFLECTION: "Reflected, not traced further",
        UNTRACED_TRANSMISSION: "Transmitted, not traced further",
        COATING_ABSORPTION: "Lost in a coating",
        BULK_ABSORPTION: "Absorbed in a material",
        BULK_LOSS_UNKNOWN: "Material loss not known",
        POLARIZER_REJECTION: "Rejected by a polarizer",
        ELEMENT_TRANSMISSION_LOSS: "Lost in an element",
        ATTENUATOR_ABSORPTION: "Absorbed by an attenuator",
        BLOCKED_BACK_SIDE: "Blocked by an element's back side",
        BLOCKED_BY_BACK_SIDE: "Blocked by an element's back side",
        TERMINATED_OUT_OF_MODEL: "Ended outside the model's scope",
        BELOW_POWER_FLOOR: "Too weak to follow",
        SOURCE_NOT_TRACED: "Source line not traced",
        UNMODELLED_RESPONSE: "Not covered by the element's model",
        UNTRACED_DIFFRACTION_ORDERS: "Other diffraction orders or reflection at a diffractive face, not traced",
        SOURCE_NOT_DERIVED: "Possible emission excited by untraced light, not derived",
        SURFACE_SCATTER: "Scattered at a surface",
        BULK_SCATTER: "Scattered in a material",
        NONLINEAR_CONVERSION: "Converted to a second harmonic",
        PATH_LIMIT: "Path budget limit",
        STEP_LIMIT: "Step budget limit",
        INTERACTION_LIMIT: "Interaction limit",
        TRUNCATED: "Truncated",
        MAX_INTERACTIONS: "Interaction limit",
        ZERO_POWER: "Too weak to follow",
        TRACE_BUDGET: "Trace budget used up",
        GRAZING_INCIDENCE: "Grazing incidence",
        MEDIUM_MISMATCH: "Media do not match",
        MATERIAL_OUT_OF_RANGE: "Outside the material's wavelength range",
        COATING_OUT_OF_RANGE: "Outside the coating's data range",
        DEGENERATE_SURFACE: "Undefined surface direction",
        ANNULAR_BEAM_NOT_FOLLOWED: "Ring-shaped beam not followed",
        TRUNCATED_BEAM_NOT_FOLLOWED: "Truncated beam not followed",
        ND_UNCOATED_REGION: "Met the attenuator's uncoated region",
        FARADAY_RESPONSE_UNAVAILABLE: "No Faraday rotator data",
        RETARDANCE_UNAVAILABLE: "No retardance data",
        DIFFRACTIVE_ORDER_NONPROPAGATING: "The followed diffraction order does not propagate",
        LEFT_THROUGH_SIDE: "Left an element through its side"
      },
      issues: {
        INVALID_INPUT: "The input is invalid",
        ZERO_LENGTH_VECTOR: "A direction vector or rotation has zero length",
        NON_UNIT_VECTOR: "A direction vector is not a unit vector",
        NON_UNIT_QUATERNION: "A rotation quaternion is not a unit quaternion",
        DEGENERATE_SURFACE: "A surface's geometry is degenerate or invalid",
        DUPLICATE_ID: "Two items share one ID",
        UNKNOWN_REFERENCE: "A reference names an item that does not exist",
        UNSUPPORTED_SCHEMA_VERSION: "This data format version is not supported",
        GRAZING_INCIDENCE: "A beam meets a surface near grazing incidence",
        PARALLEL_RAY: "A beam travels parallel to a thin-lens plane and is not traced there",
        TIR_BOUNDARY: "A beam meets a surface close to the critical angle of total internal reflection",
        MAX_INTERACTIONS: "A path reached the per-path interaction limit",
        MAX_PATHS: "The trace reached its path limit",
        MAX_BEAM_PAIRS: "Only the first beam pairs on this plane were analysed",
        RETURN_ANALYSIS_BUDGET: "The return-light analysis reached its work limit; the bounds that depend on it are withheld",
        MEDIUM_MISMATCH: "The beam's medium does not match the medium on that side of the surface",
        BLOCKED_BY_BACK_SIDE: "A beam meets the back of a mirror, reflection grating or modulator and is blocked",
        ZERO_POWER: "Light at or below the power floor was not followed, or no power arrives on the route measured",
        NUMERICAL_FAILURE: "The calculation failed numerically",
        CLIPPED: "An aperture or opaque edge clipped the beam",
        BEAM_CENTER_OUTSIDE_APERTURE: "The beam's centre lies outside the aperture",
        INCOMPLETE_ENVELOPE: "Part of a beam falls, or may fall, beside the active area or surface it is counted on; the value is a bound or not known",
        MONITOR_MISSED: "The beam arrives outside the detector's acceptance angle and is not detected",
        MATERIAL_OUT_OF_RANGE: "The wavelength or temperature lies outside the material's data range",
        MATERIAL_INVALID: "A material definition is invalid",
        COATING_OUT_OF_RANGE: "The wavelength or angle of incidence lies outside the coating's data",
        UNKNOWN_MATERIAL: "The material is not known",
        BULK_LOSS_NOT_ESTABLISHED: "The material's absorption at this wavelength is not known",
        GAUSSIAN_POINT_PUPIL: "A point pupil has no paraxial Gaussian beam envelope",
        GAUSSIAN_HIGH_NA: "The beam diverges too fast for the Gaussian beam model",
        GAUSSIAN_NEAR_HIGH_NA: "The beam's divergence is near the Gaussian beam model's limit",
        GAUSSIAN_SURFACE_TOO_STRONG: "The beam is too large against the surface's radius of curvature for the Gaussian beam model",
        GAUSSIAN_LARGE_AOI: "The angle of incidence is too large for an accurate Gaussian beam step",
        GAUSSIAN_SEVERE_TRUNCATION: "An aperture cuts the beam too much for a Gaussian model",
        GAUSSIAN_TRUNCATION: "An aperture truncates the beam slightly; it is no longer exactly Gaussian",
        GAUSSIAN_TWISTED_ASTIGMATISM: "Twisted astigmatism lies outside the Gaussian beam model",
        GAUSSIAN_PLANE_AXIAL_SPREAD: "The beam's footprint spans much of its Rayleigh range along the axis; values on the plane are approximate",
        GAUSSIAN_INVALIDATED_UPSTREAM: "The beam's Gaussian state was lost upstream",
        GAUSSIAN_ABERRATION_DOMINATED: "The beam is aberration dominated; its Gaussian beam size does not hold",
        RETARDER_OBLIQUE_INCIDENCE: "A waveplate or polarizer is crossed obliquely; its thin-element model loses accuracy",
        POLARIZATION_BASIS_DRIFT: "The transported polarization basis drifted and was re-orthonormalized",
        BIREFRINGENT_MEDIUM_UNSUPPORTED: "This use of a birefringent crystal lies outside the model",
        BIREFRINGENT_INTERFACE_APPROXIMATE: "A crystal face's split between ordinary and extraordinary waves is approximate",
        CRYSTAL_LAYER_INTERFERENCE: "Interference in a thin layer between two crystal faces is stated as a range",
        GAUSSIAN_ANISOTROPIC_MEDIUM: "Anisotropic diffraction in a crystal exceeds the Gaussian beam model",
        NONLINEAR_CONVERSION_OUT_OF_SCOPE: "The nonlinear frequency conversion lies outside the model's scope",
        HARMONIC_BEAM_NOT_GAUSSIAN: "Walk-off widens the harmonic beam; it is traced without a Gaussian state",
        GRADIENT_INDEX_UNSUPPORTED: "This use of a gradient-index medium lies outside the model",
        COHERENCE_UNDEFINED: "The beams' mutual coherence is not defined",
        NO_FRINGES: "The beams form no fringes on this plane",
        BEAMS_NOT_OVERLAPPING: "The two beams do not overlap on the plane",
        INCOHERENT_SOURCES: "The two beams are mutually incoherent",
        WAVELENGTH_MISMATCH: "The two beams have different wavelengths",
        ORTHOGONAL_POLARIZATION: "The two polarizations are orthogonal; no fringes form",
        PHASE_UNDEFINED: "The phase is not defined",
        PARTIAL_POLARIZATION_COMPONENTS: "The two beams are mutually incoherent polarization components of one source",
        GROUP_DELAY_UNDEFINED: "The group delay is not defined",
        UNSUPPORTED_METRIC: "The metric is not supported",
        OUT_OF_MODEL_SCOPE: "Outside the model's scope",
        TARGET_NOT_MET: "The target is not met",
        OBSERVATION_NOT_REACHED: "No beam reaches the plane's active area",
        POWER_BALANCE_RESIDUAL: "The power balance leaves a residual: some power is not accounted for",
        SUPERPOSITION_WHOLE_PLANE: "The interference term is integrated over the whole plane, not only its active area",
        NO_TRACED_ARRIVAL: "No traced light arrives; the plane reads 0 W",
        TARGET_SELECTION_EMPTY: "The target's selection matches nothing of the right kind in the run",
        GAUSSIAN_CENTRAL_OBSTRUCTION: "A central obstruction lies on the chief ray; no light is on it",
        ANNULAR_BEAM_NOT_FOLLOWED: "A ring-shaped beam is not followed",
        GAUSSIAN_UNDEFINED_AFTER_AXICON: "Behind an axicon the light is not a Gaussian beam",
        SAG_SHAPE_COMBINATION_NOT_SUPPORTED: "This combination of surface shapes is not supported",
        SAG_NORMALIZATION_MISMATCH: "The coefficients' normalization does not match their indexing",
        SAG_TERM_NOT_SUPPORTED: "A polynomial term of the surface is not supported",
        SAG_APERTURE_BEYOND_NORMALIZATION: "The aperture reaches beyond the normalization radius",
        SAG_OUTSIDE_DOMAIN: "The surface profile is not defined over the whole aperture",
        SAG_INTERSECTION_NOT_CONVERGED: "Some ray-surface intersections did not converge; those rays went on as misses",
        MODEL_WAVELENGTH_OUTSIDE_BAND: "The wavelength lies outside the component model's band",
        MODEL_FIELD_ANGLE_EXCEEDED: "The field angle exceeds the component model's range",
        MODEL_BEAM_SIZE_EXCEEDED: "The beam size exceeds the component model's range",
        MODEL_POLARIZATION_NOT_VALIDATED: "The component model is not validated for this polarization",
        METRIC_NOT_VALIDATED_FOR_ELEMENT: "The element's response model is not validated for this metric",
        GRATING_RESPONSE_UNAVAILABLE: "No grating data for this case",
        GRATING_ORDER_NONPROPAGATING: "A grating order does not propagate at this wavelength and angle",
        POWER_RATING_EXCEEDED: "The exposure exceeds the element's power rating",
        POWER_RATING_MISSING: "The element has no power rating",
        POWER_RATING_CONDITIONS_MISMATCH: "No power rating applies to the light's conditions",
        POWER_RATING_CONDITIONS_NOT_VERIFIED: "A rating's test conditions cannot be checked against the light",
        INCOMPLETE_TRACE: "The trace is incomplete",
        COHERENT_BEAMS_BOUNDED: "Coherent beams meet one surface; its exposure depends on their phases and is a range",
        FAINT_LIGHT_BOUNDED: "Light left out as negligible may reach here; it is counted as a bound",
        FAINT_LIGHT_RECIRCULATES: "Light left out as negligible may go back and forth between facing surfaces",
        UNTRACED_LIGHT_BOUNDED: "Light that was not traced further may reach this plane",
        SCATTERED_LIGHT_NOT_FOLLOWED: "Scattered light is not followed",
        EXPOSURE_BOUND_WITHHELD: "An exposure upper bound on this surface is withheld",
        SURFACE_COINCIDENT_ARRIVAL: "The plane passes through a surface's hit point; it records the light arriving at that surface",
        POWER_INCOHERENT_SUM: "The power adds the beams incoherently, although their coherent sum exists",
        GEOMETRIC_POWER_BASIS: "The power is the share of pupil samples that pass, within a sampling resolution",
        POWER_TAKEN_BEFORE_PLANE: "A surface takes part of the beam before the plane; the power is a range",
        ND_DENSITY_VARIES_ACROSS_BEAM: "The attenuator's optical density varies across the beam",
        ND_UNCOATED_REGION: "The beam meets the attenuator's uncoated region",
        TRANSMISSION_MAP_PHASE_STRUCTURE: "The element's phase varies across the beam; behind it the beam is not Gaussian",
        TRANSMISSION_MAP_VARIES_ACROSS_BEAM: "The element's transmission varies across the beam; the power behind it is out of model scope",
        TRANSMISSION_MAP_EVANESCENT: "The element turns part of the light evanescent",
        DIFFRACTIVE_EFFICIENCY_NOT_STATED: "The diffractive face states no relief; the followed order's efficiency is not known",
        DIFFRACTIVE_ORDERS_NOT_TRACED: "Light in the diffractive face's other orders is not traced",
        DIFFRACTIVE_EFFICIENCY_APPROXIMATE: "The diffractive zones are narrow; the efficiency is an estimate",
        DIFFRACTIVE_ORDER_NONPROPAGATING: "The followed diffraction order does not propagate for some or all rays",
        FACET_SURFACE_NOT_TRACED: "This facet surface is outside the traced domain",
        FACET_EDGE_DIVIDES_BEAM: "A facet edge divides the beam; the part beyond it is not followed",
        GAUSSIAN_UNDEFINED_AFTER_FACETS: "Behind flat facets the beam has no Gaussian state",
        DETECTION_QUANTITY_UNAVAILABLE: "A detection quantity is not available",
        CAPABILITY_NOT_COMPUTED: "A capability this target needs was outside the evaluation",
        FACET_FACE_FITTED: "Facets in nearly one plane are traced as one flat face",
        U_AXIS_PROJECTED: "A surface's in-plane axis was projected onto the surface plane",
        SOURCE_FIELD_UNDERSAMPLED: "The source field's grid undersamples its phase",
        SOURCE_FIELD_EVANESCENT: "The source field's phase gradient makes it evanescent",
        INVALID_FOOTPRINT: "A footprint or the baseplate outline is invalid",
        PHYSICAL_INTERSECTION: "Two components' footprints overlap",
        KEEPOUT_VIOLATION: "A clearance or keep-out zone is violated",
        BEAM_ENVELOPE_BLOCKED: "A component intersects a beam's envelope",
        PLATE_BOUNDARY_VIOLATION: "A footprint extends beyond the allowed plate area",
        OPTICAL_HEIGHT_MISMATCH: "The beam meets a component away from its optical height",
        MOVING_ENVELOPE_VIOLATION: "A moving part's swept envelope collides or leaves the baseplate",
        TOOL_ACCESS_BLOCKED: "A tool-access region is blocked",
        CABLE_KEEPOUT_VIOLATION: "A cable keep-out region is violated",
        DEPENDENCY_UNAVAILABLE: "A required software package is not installed",
        JACOBIAN_ILL_CONDITIONED: "The control Jacobian is ill-conditioned",
        UNOBSERVABLE_DOF: "A degree of freedom is not observable by the sensors",
        DOF_SATURATED: "A degree of freedom reaches the end of its travel",
        BEAM_LOST: "The nominal design delivers no signal to the sensors",
        NOT_RECOVERABLE: "The alignment cannot be recovered",
        CAPTURE_RANGE_INSUFFICIENT: "The beam is lost beyond the capture range",
        LM_NOT_CONVERGED: "The Levenberg-Marquardt solve did not converge",
        SEED_REQUIRED: "A starting point is required",
        MECHANICAL_LIMIT_NOT_DECLARED: "The degree of freedom declares no travel, drift or repeatability",
        SAG_DOMAIN_INSIDE_OUTLINE: "A surface profile is not defined everywhere inside its outline",
        SURFACES_INTERSECT: "Consecutive surfaces of an element cross (a negative thickness)",
        KNIFE_EDGE: "An element thins to zero: its surfaces meet in a knife edge",
        MEDIUM_BOUNDARY_INCONSISTENT: "The media on the two sides of consecutive surfaces do not chain",
        OPTICAL_BODIES_OVERLAP: "Two optical bodies share volume",
        OPTICAL_BODIES_TOUCH: "Two optical bodies touch where light would cross from one into the other",
        MEMBER_OUTSIDE_ENVELOPE: "A member of a compound unit reaches outside the unit's envelope"
      },
      assessments: {
        MET: "Met",
        UNMET: "Unmet",
        INDETERMINATE: "Indeterminate",
        NOT_APPLICABLE: "N/A",
        NOT_COMPUTED: "Not computed",
        STALE_RUN: "Stale run"
      },
      reqOutcomes: {
        PASS: "All met",
        FAIL: "Unmet target",
        UNKNOWN: "Indeterminate",
        OUT_OF_MODEL: "Out of model scope",
        ERROR: "Error",
        INDETERMINATE: "Indeterminate",
        NO_TARGETS: "No targets",
        NOT_APPLICABLE: "Not applicable",
        NOT_COMPUTED: "Not computed",
        STALE_RUN: "Stale run"
      },
      qtyStates: {
        KNOWN: "Known",
        KNOWN_ZERO: "Known (0)",
        OUT_OF_MODEL_SCOPE: "Out of model scope",
        NOT_COMPUTED: "Not computed",
        BOUNDED: "Bounded",
        UNKNOWN: "Unknown",
        UNCOMPUTED: "Uncomputed",
        NOT_APPLICABLE: "N/A"
      },
      notices: {
        GEOMETRY_PREVIEW_ONLY: "Geometry preview only — no saved run is attached, so optical results and power values are not computed yet.",
        STALE_RUN_MISMATCH: "The attached run is outdated relative to the current Project ({reasons}). Showing current geometry only; old numbers and rays are withheld.",
        EXECUTION_PARTIAL: "Simulation reached a compute budget ({reasons}). Some quantities or target assessments are bounded or indeterminate.",
        RUN_INTEGRITY_FAILED: "Saved run files do not match their manifest hashes — treat this run as compromised or incomplete.",
        OUT_OF_MODEL_SCOPE: "One or more elements or targets fall outside the engine's declared optical model scope.",
        EXPLICIT_LOCAL_EVALUATION: "Evaluated once into a temporary directory via --evaluate. Your input Project file was not modified.",
        EVALUATE_NOT_AUTORERUN: "The Project file changed after the initial --evaluate run. The viewer does not auto-rerun simulations on file edits.",
        RAY_DATA_SUMMARY_ONLY: "Summary ray data (--ray-data summary): drawable branches and power ledger are shown; the optional per-ray plane-crossing table is absent.",
        SCHEMATIC_GEOMETRY_USED: "Schematic placeholder geometry is used for parts without resolved catalog or nominal dimensions ({parts}).",
        CONFIGURATION_NOT_IN_RUN: "Selected configuration is not recorded in the attached run; showing its uncomputed Project geometry preview only.",
        TREE_GEOMETRY_PREVIEW: "Project geometry preview of design-tree node {node}: no matching run or archived evidence, so this is not a computed result.",
        TREE_ARCHIVED_EVIDENCE: "Saved result of design-tree node {node}, checked against its recorded hash. Its run directory is not available.",
        PROJECT_CHECK_FAILED: "The Project did not pass the Engine's checks. The snapshot and source details list the problems."
      }
    },
    zh: {
      appTitle: "OS Optics 本地查看器",
      backToLive: "返回实时视图",
      backToLiveTitle: "返回实时视图（Esc）",
      figure: "制图",
      figureReady: "用当前结果制作论文插图",
      figureWaiting: "有已计算结果后可制图",
      themeLabel: "外观",
      themeSystem: "跟随系统",
      themeLight: "浅色",
      themeDark: "深色",
      langLabel: "语言",
      readOnly: "只读",
      liveConnected: "实时跟随",
      liveConnecting: "连接中",
      liveReconnecting: "重连中",
      livePolling: "轮询中",
      liveDisconnected: "已断开",
      modeComputed: "已计算结果",
      modePreview: "几何预览 · 未计算",
      modeStale: "结果已过期 · 工程已更新",
      modeNone: "等待有效输入",
      geomOnlyBadge: "仅几何预览",
      schematicBadge: "含示意几何",
      sceneTitle: "光路与追迹光线",
      updating3d: "正在同步 3D 光路…",
      updatingRev: "正在同步 Rev #{rev}…",
      execTitle: "结果与执行状态",
      powerTitle: "功率账本",
      targetsTitle: "指标达成评估",
      powerScope: "目标只包含功率。像质与杂散光需另行评估。",
      powerMet: "已登记功率目标达标 {n}",
      quantitiesTitle: "观测面物理量",
      branchesTitle: "光线分支明细",
      detailsTitle: "快照绑定与来源详情",
      partsUnit: "个元件",
      branchesUnit: "条分支",
      drawableRaysUnit: "条可绘光线",
      crossingsUnit: "条平面交叉",
      summaryRaysTag: "摘要光线模式",
      noRaysPreview: "仅几何布局预览，尚无追迹光线",
      kpiExecution: "执行状态",
      kpiRequirements: "指标要求",
      kpiIntegrity: "完整性与新鲜度",
      notComputed: "尚未计算",
      completeLabel: "已完成",
      partialLabel: "部分完成",
      partialSub: "触及计算预算",
      failedLabel: "执行失败",
      notRecorded: "未记录",
      targetsCountSub: "共 {n} 项指标",
      inScope: "模型范围内",
      outOfScope: "超出模型范围",
      consistent: "校验一致",
      integrityFailed: "哈希不一致",
      notChecked: "未校验",
      freshCurrent: "最新匹配",
      freshHistorical: "历史过期",
      freshUndetermined: "无法判定",
      freshRunOnly: "仅打开运行目录",
      freshNoRun: "无关联运行",
      conservedYes: "功率守恒",
      conservedNo: "残差超容差",
      totalInput: "总输入功率",
      residualPower: "功率残差",
      colChannel: "功率去向通道",
      colPower: "功率",
      colShare: "占比",
      colElement: "元件",
      colTarget: "目标指标",
      colAssessment: "判定",
      colValue: "实测值 / 约束范围",
      colPlane: "观测面",
      colState: "状态",
      colTotalPower: "总功率",
      colCompleteness: "完备性",
      colBranch: "分支",
      colOrigin: "来源",
      colWavelength: "波长",
      colFinalPower: "末端功率",
      colTermination: "终止状态",
      byElementSummary: "按元件查看功率去向",
      noTargets: "当前工程未声明目标指标。",
      noQuantities: "当前工程未声明观测面。",
      noBranchesComputed: "暂无光线分支记录。",
      noBranchesPreview: "当前为几何预览模式，尚未执行光线追迹。",
      powerUnavailableNoRun: "当前工程未关联已保存的计算结果。界面仅展示标称几何布局，不代表任何光学计算结果。",
      powerUnavailableStale: "关联的运行结果对应较早版本的工程。为防止把旧数据错误归因到新设计，旧功率账本与光线已隐藏，仅展示最新工程几何。",
      powerUnavailableConfigNotInRun: "所选构型在工程中已声明，但未被关联的运行目录记录；当前仅展示该构型的标称几何预览（未计算）。",
      powerUnavailableOther: "当前快照无可用功率账本。",
      tryEvaluateHint: "如需在不修改原工程文件的前提下执行一次本地计算：",
      waitingTag: "等待写入",
      errorTag: "读取异常",
      waitingHolding: "检测到文件未写齐或校验未通过——已保持上一份有效快照（Rev #{rev}），确保几何与数值严格一致；待文件写入完整后自动恢复更新。",
      cannotShow: "暂时无法显示此结果。服务器说明：{message}",
      waitingIntegrityHolding: "运行目录未通过 manifest 完整性校验（可能处于半写入或新旧文件混杂状态）——已保持上一份有效快照（Rev #{rev}），待有效结果落盘后自动恢复。",
      exhaustedBudgets: "触发计算预算上限：{list}。部分物理量或目标判定为有界区间或待定状态。",
      validationProblems: "工程校验发现 {count} 项问题，可展开下方「快照绑定与来源详情」查看。",
      historicalTitle: "已隔离的历史运行记录（不代表当前工程）",
      historicalReasons: "原因",
      problemsTitle: "工程检查发现的问题",
      detailInputPath: "输入路径",
      detailProjectPath: "工程文件",
      detailRunDir: "运行目录",
      detailRootRunDir: "根运行目录",
      detailConfig: "构型",
      detailSnapshotId: "快照 ID",
      detailProjectHash: "工程哈希",
      detailRootProjectHash: "根工程哈希",
      detailInputHash: "引擎输入哈希",
      detailResultHash: "结果哈希",
      detailSceneHash: "场景哈希",
      detailRayDataMode: "光线数据模式",
      detailGeometrySources: "几何来源",
      detailSchematicParts: "示意占位元件",
      detailPlaceholderParts: "视图标记件",
      detailVersions: "版本信息",
      detailConversation: "记录的对话",
      noRecordedConversation: "无记录的对话",
      thisConversation: "本对话",
      otherConversation: "其他对话",
      detailEvalMode: "计算模式",
      evalModeNone: "直接只读本地输入",
      evalModeTemp: "显式单次 --evaluate（临时目录运行，未修改原文件）",
      completeTag: "完整",
      boundedTag: "有界",
      incompleteTag: "不完整",
      uncomputedTag: "未计算",
      upperBoundFmt: "≤ {val}",
      lowerBoundFmt: "≥ {val}",
      untracedFmt: "未追迹诊断值 {val}",
      unknownFateFmt: "去向未明 {val}",
      crossingsFmt: "探测交点贡献 {val}",
      primaryOrigin: "主光束",
      origins: {
        beam_splitter_reflection: "分束镜反射",
        beam_splitter_transmission: "分束镜透射",
        reflection: "反射分支",
        transmission: "透射分支",
        diffraction: "衍射分支"
      },
      noticeTagInfo: "提示",
      noticeTagWarn: "注意",
      noticeTagErr: "异常",
      channels: {
        DETECTED: "探测器接收",
        ABSORBED: "元件吸收",
        OUTSIDE_ACTIVE_AREA: "有效区外截断",
        OUTSIDE_ACCEPTANCE: "超出探测器接收角",
        ESCAPED: "逸出系统",
        CLIPPED: "被镜框或遮挡物拦截",
        APERTURE_TRUNCATION: "孔径截断",
        UNTRACED_REFLECTION: "反射光，未继续追迹",
        UNTRACED_TRANSMISSION: "透射光，未继续追迹",
        COATING_ABSORPTION: "膜层损耗",
        BULK_ABSORPTION: "材料吸收",
        BULK_LOSS_UNKNOWN: "材料损耗未知",
        POLARIZER_REJECTION: "被偏振片滤除",
        ELEMENT_TRANSMISSION_LOSS: "元件透过损耗",
        ATTENUATOR_ABSORPTION: "衰减片吸收",
        BLOCKED_BACK_SIDE: "被元件背面挡住",
        BLOCKED_BY_BACK_SIDE: "被元件背面挡住",
        TERMINATED_OUT_OF_MODEL: "超出模型范围而终止",
        BELOW_POWER_FLOOR: "功率过低，不再追迹",
        SOURCE_NOT_TRACED: "光源谱线未追迹",
        UNMODELLED_RESPONSE: "元件模型未涵盖",
        UNTRACED_DIFFRACTION_ORDERS: "衍射面上其他衍射级次或反射光，未追迹",
        SOURCE_NOT_DERIVED: "未追迹光可能激发的发射，未推导",
        SURFACE_SCATTER: "表面散射",
        BULK_SCATTER: "材料内散射",
        NONLINEAR_CONVERSION: "转换为二次谐波",
        PATH_LIMIT: "路径预算截断",
        STEP_LIMIT: "步数预算截断",
        INTERACTION_LIMIT: "交互次数上限",
        TRUNCATED: "能量截断",
        MAX_INTERACTIONS: "交互次数上限",
        ZERO_POWER: "功率过低，不再追迹",
        TRACE_BUDGET: "追迹预算用尽",
        GRAZING_INCIDENCE: "掠入射",
        MEDIUM_MISMATCH: "介质不匹配",
        MATERIAL_OUT_OF_RANGE: "超出材料波长范围",
        COATING_OUT_OF_RANGE: "超出膜层数据范围",
        DEGENERATE_SURFACE: "表面方向无法确定",
        ANNULAR_BEAM_NOT_FOLLOWED: "环形光束未继续追迹",
        TRUNCATED_BEAM_NOT_FOLLOWED: "截断光束未继续追迹",
        ND_UNCOATED_REGION: "落在衰减片未镀膜区",
        FARADAY_RESPONSE_UNAVAILABLE: "缺少法拉第旋转器数据",
        RETARDANCE_UNAVAILABLE: "缺少相位延迟数据",
        DIFFRACTIVE_ORDER_NONPROPAGATING: "所追迹的衍射级次不传播",
        LEFT_THROUGH_SIDE: "从元件侧面射出"
      },
      issues: {
        INVALID_INPUT: "输入无效",
        ZERO_LENGTH_VECTOR: "方向矢量或旋转的长度为零",
        NON_UNIT_VECTOR: "方向矢量不是单位矢量",
        NON_UNIT_QUATERNION: "旋转四元数不是单位四元数",
        DEGENERATE_SURFACE: "表面几何退化或无效",
        DUPLICATE_ID: "存在重复的标识符",
        UNKNOWN_REFERENCE: "引用了不存在的对象",
        UNSUPPORTED_SCHEMA_VERSION: "不支持此数据格式版本",
        GRAZING_INCIDENCE: "光束以接近掠入射的角度射到表面",
        PARALLEL_RAY: "光束平行于薄透镜平面传播，此处不追迹",
        TIR_BOUNDARY: "光束入射角接近全反射临界角",
        MAX_INTERACTIONS: "路径达到单条路径的相互作用次数上限",
        MAX_PATHS: "追迹达到路径数上限",
        MAX_BEAM_PAIRS: "此观测面上只分析了前若干对光束",
        RETURN_ANALYSIS_BUDGET: "回返光分析达到计算量上限，依赖它的上界未给出",
        MEDIUM_MISMATCH: "光束所在介质与表面该侧的介质不一致",
        BLOCKED_BY_BACK_SIDE: "光束射到反射镜、反射光栅或调制器背面而被阻挡",
        ZERO_POWER: "功率不高于功率下限的光未继续追迹，或所测路径上没有功率到达",
        NUMERICAL_FAILURE: "数值计算失败",
        CLIPPED: "光束被孔径或不透光的边缘截断",
        BEAM_CENTER_OUTSIDE_APERTURE: "光束中心位于孔径之外",
        INCOMPLETE_ENVELOPE: "光束有一部分落在或可能落在所计入的有效区域或表面之外，该值为界限值或未知",
        MONITOR_MISSED: "光束入射角超出探测器接收角，未被探测",
        MATERIAL_OUT_OF_RANGE: "波长或温度超出材料数据范围",
        MATERIAL_INVALID: "材料定义无效",
        COATING_OUT_OF_RANGE: "波长或入射角超出膜层数据范围",
        UNKNOWN_MATERIAL: "未知材料",
        BULK_LOSS_NOT_ESTABLISHED: "材料在此波长的体吸收未知",
        GAUSSIAN_POINT_PUPIL: "点光瞳没有近轴高斯光束包络",
        GAUSSIAN_HIGH_NA: "光束发散角过大，超出高斯光束模型适用范围",
        GAUSSIAN_NEAR_HIGH_NA: "光束发散角接近高斯光束模型的适用上限",
        GAUSSIAN_SURFACE_TOO_STRONG: "光束尺寸相对表面曲率半径过大，超出高斯光束模型适用范围",
        GAUSSIAN_LARGE_AOI: "入射角过大，高斯光束模型精度下降",
        GAUSSIAN_SEVERE_TRUNCATION: "孔径截断过多，高斯模型不适用",
        GAUSSIAN_TRUNCATION: "孔径轻微截断光束，光束不再严格为高斯分布",
        GAUSSIAN_TWISTED_ASTIGMATISM: "出现扭曲像散，超出高斯光束模型范围",
        GAUSSIAN_PLANE_AXIAL_SPREAD: "光斑沿光轴跨越瑞利距离的较大部分，观测面上的值为近似值",
        GAUSSIAN_INVALIDATED_UPSTREAM: "光束的高斯光束状态在上游已失效",
        GAUSSIAN_ABERRATION_DOMINATED: "光束以像差为主，高斯光束尺寸不再成立",
        RETARDER_OBLIQUE_INCIDENCE: "斜入射通过波片或偏振片，其薄元件模型精度下降",
        POLARIZATION_BASIS_DRIFT: "传递的偏振基偏离正交归一，已重新正交归一化",
        BIREFRINGENT_MEDIUM_UNSUPPORTED: "双折射晶体的此种用法超出模型范围",
        BIREFRINGENT_INTERFACE_APPROXIMATE: "晶体面在寻常光与非常光之间的功率分配为近似值",
        CRYSTAL_LAYER_INTERFERENCE: "两晶体面之间薄层的干涉以范围给出",
        GAUSSIAN_ANISOTROPIC_MEDIUM: "晶体中的各向异性衍射超出高斯光束模型范围",
        NONLINEAR_CONVERSION_OUT_OF_SCOPE: "非线性频率转换超出模型适用范围",
        HARMONIC_BEAM_NOT_GAUSSIAN: "走离效应使谐波光束展宽，追迹时不带高斯光束状态",
        GRADIENT_INDEX_UNSUPPORTED: "梯度折射率介质的此种用法超出模型范围",
        COHERENCE_UNDEFINED: "光束之间的相干性无法确定",
        NO_FRINGES: "光束在此观测面上不形成干涉条纹",
        BEAMS_NOT_OVERLAPPING: "两束光在观测面上不重叠",
        INCOHERENT_SOURCES: "两束光互不相干",
        WAVELENGTH_MISMATCH: "两束光波长不同",
        ORTHOGONAL_POLARIZATION: "两束光偏振正交，不形成干涉条纹",
        PHASE_UNDEFINED: "相位无定义",
        PARTIAL_POLARIZATION_COMPONENTS: "两束光是同一光源互不相干的两个偏振分量",
        GROUP_DELAY_UNDEFINED: "群时延无法确定",
        UNSUPPORTED_METRIC: "不支持该指标量",
        OUT_OF_MODEL_SCOPE: "超出模型适用范围",
        TARGET_NOT_MET: "指标未达成",
        OBSERVATION_NOT_REACHED: "没有光束到达观测面有效区域",
        POWER_BALANCE_RESIDUAL: "功率平衡存在残差，部分功率去向未记录",
        SUPERPOSITION_WHOLE_PLANE: "干涉项按整个平面积分，而非仅在有效区域内",
        NO_TRACED_ARRIVAL: "无追迹光到达，观测面功率为 0 W",
        TARGET_SELECTION_EMPTY: "指标的选择条件在本次运行中没有匹配到所需类型的对象",
        GAUSSIAN_CENTRAL_OBSTRUCTION: "中心遮拦挡住主光线，主光线上无光",
        ANNULAR_BEAM_NOT_FOLLOWED: "环形光束未继续追迹",
        GAUSSIAN_UNDEFINED_AFTER_AXICON: "经轴锥镜后光不再是高斯光束",
        SAG_SHAPE_COMBINATION_NOT_SUPPORTED: "不支持此种面形组合",
        SAG_NORMALIZATION_MISMATCH: "系数的归一化方式与其编号方案不匹配",
        SAG_TERM_NOT_SUPPORTED: "不支持面形的某个多项式项",
        SAG_APERTURE_BEYOND_NORMALIZATION: "孔径超出归一化半径",
        SAG_OUTSIDE_DOMAIN: "面形在部分孔径内无定义",
        SAG_INTERSECTION_NOT_CONVERGED: "部分光线与表面的求交未收敛，这些光线按未击中处理",
        MODEL_WAVELENGTH_OUTSIDE_BAND: "波长超出元件模型的适用波段",
        MODEL_FIELD_ANGLE_EXCEEDED: "视场角超出元件模型的适用范围",
        MODEL_BEAM_SIZE_EXCEEDED: "光束尺寸超出元件模型的适用范围",
        MODEL_POLARIZATION_NOT_VALIDATED: "元件模型未针对此偏振态验证",
        METRIC_NOT_VALIDATED_FOR_ELEMENT: "元件响应模型未针对此指标量验证",
        GRATING_RESPONSE_UNAVAILABLE: "缺少此情形的光栅数据",
        GRATING_ORDER_NONPROPAGATING: "光栅的某衍射级次在此波长和入射角下不传播",
        POWER_RATING_EXCEEDED: "辐照超出元件的功率耐受额定值",
        POWER_RATING_MISSING: "元件未给出功率耐受额定值",
        POWER_RATING_CONDITIONS_MISMATCH: "没有适用于此光照条件的功率额定值",
        POWER_RATING_CONDITIONS_NOT_VERIFIED: "无法核对额定值的测试条件是否与此光照相符",
        INCOMPLETE_TRACE: "追迹不完整",
        COHERENT_BEAMS_BOUNDED: "相干光束射到同一表面，辐照取决于其相位，以范围给出",
        FAINT_LIGHT_BOUNDED: "被忽略的微弱光可能到达此处，以上界计入",
        FAINT_LIGHT_RECIRCULATES: "被忽略的微弱光可能在相对的表面之间往返",
        UNTRACED_LIGHT_BOUNDED: "未继续追迹的光可能到达此观测面",
        SCATTERED_LIGHT_NOT_FOLLOWED: "散射光未继续追迹",
        EXPOSURE_BOUND_WITHHELD: "此表面的辐照上界未给出",
        SURFACE_COINCIDENT_ARRIVAL: "观测面经过表面的交点，记录的是到达该表面的光",
        POWER_INCOHERENT_SUM: "功率按非相干方式相加，尽管存在相干叠加结果",
        GEOMETRIC_POWER_BASIS: "功率按通过的光瞳采样比例计算，精度受采样分辨率限制",
        POWER_TAKEN_BEFORE_PLANE: "观测面前有表面截取部分光束，功率以范围给出",
        ND_DENSITY_VARIES_ACROSS_BEAM: "衰减片的光密度在光束截面内变化",
        ND_UNCOATED_REGION: "光束落在衰减片的未镀膜区",
        TRANSMISSION_MAP_PHASE_STRUCTURE: "元件相位在光束截面内变化，其后光束不再是高斯光束",
        TRANSMISSION_MAP_VARIES_ACROSS_BEAM: "元件透过率在光束截面内变化，其后功率超出模型范围",
        TRANSMISSION_MAP_EVANESCENT: "元件使部分光成为倏逝波",
        DIFFRACTIVE_EFFICIENCY_NOT_STATED: "衍射面未给出浮雕结构，所追迹级次的衍射效率未知",
        DIFFRACTIVE_ORDERS_NOT_TRACED: "衍射面其他级次的光未追迹",
        DIFFRACTIVE_EFFICIENCY_APPROXIMATE: "衍射环带过窄，衍射效率为估计值",
        DIFFRACTIVE_ORDER_NONPROPAGATING: "所追迹的衍射级次对部分或全部光线不传播",
        FACET_SURFACE_NOT_TRACED: "此面片表面不在追迹范围内",
        FACET_EDGE_DIVIDES_BEAM: "面片边缘分割光束，越过边缘的部分未继续追迹",
        GAUSSIAN_UNDEFINED_AFTER_FACETS: "经平面面片后光束无高斯光束状态",
        DETECTION_QUANTITY_UNAVAILABLE: "探测量不可用",
        CAPABILITY_NOT_COMPUTED: "此指标所需的计算功能不在本次评估范围内",
        FACET_FACE_FITTED: "近似共面的面片按一个平面追迹",
        U_AXIS_PROJECTED: "表面的面内方向轴不在面内，已投影到表面平面",
        SOURCE_FIELD_UNDERSAMPLED: "光源场的采样网格对其相位欠采样",
        SOURCE_FIELD_EVANESCENT: "光源场的相位梯度使其成为倏逝场",
        INVALID_FOOTPRINT: "元件占位轮廓或底板轮廓无效",
        PHYSICAL_INTERSECTION: "两个元件的占位区重叠",
        KEEPOUT_VIOLATION: "间隙不足或侵入禁入区",
        BEAM_ENVELOPE_BLOCKED: "元件与光束包络相交",
        PLATE_BOUNDARY_VIOLATION: "占位区超出底板允许区域",
        OPTICAL_HEIGHT_MISMATCH: "光束与元件的交点偏离其光轴高度",
        MOVING_ENVELOPE_VIOLATION: "运动部件的扫掠包络发生碰撞或超出底板",
        TOOL_ACCESS_BLOCKED: "工具操作空间被占用",
        CABLE_KEEPOUT_VIOLATION: "线缆禁入区被侵占",
        DEPENDENCY_UNAVAILABLE: "缺少所需的软件包",
        JACOBIAN_ILL_CONDITIONED: "控制雅可比矩阵病态",
        UNOBSERVABLE_DOF: "某自由度无法被传感器观测",
        DOF_SATURATED: "某自由度达到行程极限（饱和）",
        BEAM_LOST: "标称设计未向传感器提供信号",
        NOT_RECOVERABLE: "无法恢复对准",
        CAPTURE_RANGE_INSUFFICIENT: "超出捕获范围，光束丢失",
        LM_NOT_CONVERGED: "列文伯格-马夸尔特（LM）求解未收敛",
        SEED_REQUIRED: "需要提供初始值",
        MECHANICAL_LIMIT_NOT_DECLARED: "该自由度未声明行程、漂移或重复精度",
        SAG_DOMAIN_INSIDE_OUTLINE: "面形在其外轮廓内并非处处有定义",
        SURFACES_INTERSECT: "元件相邻表面相交（厚度为负）",
        KNIFE_EDGE: "元件厚度减为零，表面相交成刀口边",
        MEDIUM_BOUNDARY_INCONSISTENT: "相邻表面两侧的介质不衔接",
        OPTICAL_BODIES_OVERLAP: "两个光学体相互重叠",
        OPTICAL_BODIES_TOUCH: "两个光学体在光线穿过处相接触",
        MEMBER_OUTSIDE_ENVELOPE: "组合单元的成员超出单元包络"
      },
      assessments: {
        MET: "达成",
        UNMET: "未达成",
        INDETERMINATE: "待定",
        NOT_APPLICABLE: "不适用",
        NOT_COMPUTED: "未计算",
        STALE_RUN: "结果过期"
      },
      reqOutcomes: {
        PASS: "全部达成",
        FAIL: "存在未达成",
        UNKNOWN: "待定",
        OUT_OF_MODEL: "超出模型范围",
        ERROR: "错误",
        INDETERMINATE: "待定",
        NO_TARGETS: "无指标",
        NOT_APPLICABLE: "不适用",
        NOT_COMPUTED: "未计算",
        STALE_RUN: "结果过期"
      },
      qtyStates: {
        KNOWN: "确定",
        KNOWN_ZERO: "确定 (0)",
        OUT_OF_MODEL_SCOPE: "超出模型范围",
        NOT_COMPUTED: "未计算",
        BOUNDED: "有界区间",
        UNKNOWN: "未知",
        UNCOMPUTED: "未计算",
        NOT_APPLICABLE: "不适用"
      },
      notices: {
        GEOMETRY_PREVIEW_ONLY: "当前仅展示工程几何预览，未关联运行结果，因此尚未生成光学计算与功率数据。",
        STALE_RUN_MISMATCH: "关联的运行结果相对当前工程已过期（{reasons}）。仅展示新工程几何，旧数值与光线已隐藏。",
        EXECUTION_PARTIAL: "本次仿真触发了计算预算上限（{reasons}），部分观测物理量或目标指标处于有界/待定状态。",
        RUN_INTEGRITY_FAILED: "运行目录中的文件与 manifest 校验哈希不一致，结果可能不完整或被改动。",
        OUT_OF_MODEL_SCOPE: "部分元件或目标超出了当前引擎声明的光学模型适用范围。",
        EXECUTION_NOT_RECORDED: "这份结果未记录执行状态，无法确认计算是否完成。",
        TARGETS_INDETERMINATE: "以下目标尚无法判定，请查看目标说明和问题代码。",
        POWER_NOT_COMPUTED: "以下观测面的功率尚未计算，请先请求功率计算。",
        POWER_NO_UPPER_BOUND: "以下观测面未报告功率上界，请核对物理量状态和模型适用范围，不可据此估算透过率。",
        POWER_LIMITED: "请核对以下观测面的功率状态与边界，单凭所列数值无法确定准确透过率。",
        UNTRACED_POWER_DIAGNOSTIC: "未追迹功率仅供诊断，各项贡献可能重叠，合计可能超过输入。请勿与已追迹功率相加或视为损耗。",
        EXPLICIT_LOCAL_EVALUATION: "已通过显式 --evaluate 在临时目录完成一次本地计算，原始工程文件未被修改。",
        EVALUATE_NOT_AUTORERUN: "工程文件在初始 --evaluate 后已修改；为避免频繁重算，查看器不会在文件保存时自动重新运行仿真。",
        RAY_DATA_SUMMARY_ONLY: "当前运行保存为摘要光线模式（--ray-data summary）：3D 光线分支与功率账本完整可用，可选的逐光线平面交叉明细表未记录。",
        SCHEMATIC_GEOMETRY_USED: "部分未计算元件缺少目录或标称尺寸（{parts}），已按示意占位几何绘制并明确标注。",
        CONFIGURATION_NOT_IN_RUN: "所选构型未包含在关联的运行目录中，当前仅展示该构型的未计算工程几何预览。",
        TREE_GEOMETRY_PREVIEW: "设计树节点 {node} 的工程几何预览：没有匹配的运行结果或归档证据，因此这不是计算结果。",
        TREE_ARCHIVED_EVIDENCE: "设计树节点 {node} 的归档结果，已核对记录的哈希。其运行目录已不可用。",
        PROJECT_CHECK_FAILED: "工程未通过引擎检查，具体问题见“快照绑定与来源详情”。"
      }
    }
  };

  // The language: prefs.js decides it (?lang=, then the host workbench when embedded, then the user's stored choice,
  // then the system language) and tells this page when it changes.
  function detectLang() {
    var P = window.OSOPrefs;
    if (P) {
      return P.locale.resolved() === "zh-CN" ? "zh" : "en";
    }
    var nav = (navigator.language || "en").toLowerCase();
    return nav.indexOf("zh") === 0 ? "zh" : "en";
  }

  var lang = detectLang();

  function t(key, vars) {
    var dict = STRINGS[lang] || STRINGS.en;
    var val = dict[key];
    if (val === undefined) {
      val = STRINGS.en[key] !== undefined ? STRINGS.en[key] : key;
    }
    if (typeof val === "string" && vars) {
      Object.keys(vars).forEach(function (k) {
        val = val.replace("{" + k + "}", function () { return String(vars[k]); });
      });
    }
    return val;
  }

  function el(id) {
    return document.getElementById(id);
  }

  function getActiveFrame() {
    return el(activeFrameSlot === "a" ? "engine-frame-a" : "engine-frame-b");
  }

  function getStagingFrame() {
    return el(activeFrameSlot === "a" ? "engine-frame-b" : "engine-frame-a");
  }

  function clear(node) {
    while (node.firstChild) {
      node.removeChild(node.firstChild);
    }
  }

  function h(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) {
      node.className = cls;
    }
    if (text !== undefined && text !== null) {
      node.textContent = String(text);
    }
    return node;
  }

  function shortHash(val) {
    if (!val || typeof val !== "string") {
      return "—";
    }
    return val.length > 12 ? val.slice(0, 12) : val;
  }

  function formatPower(watts) {
    if (watts === null || watts === undefined || !isFinite(watts)) {
      return "—";
    }
    var abs = Math.abs(watts);
    if (abs === 0) {
      return "0 W";
    }
    if (abs >= 0.99995) {
      return Number(watts.toPrecision(5)) + " W";
    }
    if (abs >= 0.99995e-3) {
      return Number((watts * 1e3).toPrecision(5)) + " mW";
    }
    if (abs >= 0.99995e-6) {
      return Number((watts * 1e6).toPrecision(5)) + " µW";
    }
    if (abs >= 0.99995e-9) {
      return Number((watts * 1e9).toPrecision(4)) + " nW";
    }
    return watts.toExponential(3) + " W";
  }

  function formatExactWatts(watts) {
    if (watts === null || watts === undefined || !isFinite(watts)) {
      return "";
    }
    return watts === 0 ? "0 W" : watts.toExponential(6) + " W";
  }

  function formatNumber(val, unit) {
    if (val === null || val === undefined) {
      return "—";
    }
    if (typeof val === "number") {
      if (!isFinite(val)) {
        return String(val);
      }
      var abs = Math.abs(val);
      var s;
      if (abs === 0) {
        s = "0";
      } else if (abs >= 1e-3 && abs < 1e5) {
        s = String(Number(val.toPrecision(5)));
      } else {
        s = val.toExponential(3);
      }
      return unit ? s + " " + unit : s;
    }
    return unit ? String(val) + " " + unit : String(val);
  }

  function formatBounds(bounds, unit) {
    if (!bounds || typeof bounds !== "object") {
      return "";
    }
    var parts = [];
    if (bounds.minimum !== undefined && bounds.minimum !== null && bounds.maximum !== undefined && bounds.maximum !== null) {
      parts.push("[" + formatNumber(bounds.minimum, "") + ", " + formatNumber(bounds.maximum, unit) + "]");
    } else {
      if (bounds.minimum !== undefined && bounds.minimum !== null) {
        parts.push("≥ " + formatNumber(bounds.minimum, unit));
      }
      if (bounds.maximum !== undefined && bounds.maximum !== null) {
        parts.push("≤ " + formatNumber(bounds.maximum, unit));
      }
    }
    if (bounds.target_value !== undefined && bounds.target_value !== null) {
      var tol = bounds.tolerance !== undefined ? bounds.tolerance : bounds.tolerance_abs;
      if (tol !== undefined && tol !== null) {
        parts.push(formatNumber(bounds.target_value, "") + " ± " + formatNumber(tol, unit));
      } else {
        parts.push("= " + formatNumber(bounds.target_value, unit));
      }
    }
    return parts.join(" · ");
  }

  function rgbCss(rgb) {
    if (!Array.isArray(rgb) || rgb.length < 3) {
      return "#0284c7";
    }
    var r = Math.max(0, Math.min(255, Math.round(rgb[0] <= 1 ? rgb[0] * 255 : rgb[0])));
    var g = Math.max(0, Math.min(255, Math.round(rgb[1] <= 1 ? rgb[1] * 255 : rgb[1])));
    var b = Math.max(0, Math.min(255, Math.round(rgb[2] <= 1 ? rgb[2] * 255 : rgb[2])));
    return "rgb(" + r + ", " + g + ", " + b + ")";
  }

  function channelColor(name, idx) {
    if (CHANNEL_COLORS[name]) {
      return CHANNEL_COLORS[name];
    }
    return FALLBACK_COLORS[idx % FALLBACK_COLORS.length];
  }

  function channelLabel(code) {
    var map = (STRINGS[lang] && STRINGS[lang].channels) || STRINGS.en.channels;
    return map[code] || code;
  }

  // a code of the Engine's in this page's words, with the code itself beside them for a report
  function codeCell(label, code) {
    var box = h("div");
    box.appendChild(h("span", "", label));
    if (label !== code) box.appendChild(h("span", "channel-sub", code));
    return box;
  }

  function channelCell(code) {
    return code ? codeCell(channelLabel(code), code) : h("span", "", "—");
  }

  function issueLabel(code) {
    var dict = STRINGS[lang] || STRINGS.en;
    return dict.issues[code] || dict.channels[code] || code;
  }

  function assessmentLabel(code) {
    var map = (STRINGS[lang] && STRINGS[lang].assessments) || STRINGS.en.assessments;
    return map[code] || code || "—";
  }

  function assessmentTone(code) {
    if (code === "MET") return "ok";
    if (code === "UNMET") return "err";
    if (code === "INDETERMINATE" || code === "STALE_RUN") return "warn";
    return "";
  }

  function reqOutcomeLabel(code) {
    var map = (STRINGS[lang] && STRINGS[lang].reqOutcomes) || STRINGS.en.reqOutcomes;
    return map[code] || code || "—";
  }

  function qtyStateLabel(code) {
    var map = (STRINGS[lang] && STRINGS[lang].qtyStates) || STRINGS.en.qtyStates;
    return map[code] || code || "—";
  }

  function qtyStateTone(code) {
    if (code === "KNOWN" || code === "KNOWN_ZERO") return "ok";
    if (code === "BOUNDED" || code === "UNKNOWN" || code === "OUT_OF_MODEL_SCOPE") return "warn";
    return "";
  }

  function formatOrigin(branchKind) {
    if (!branchKind) {
      return t("primaryOrigin");
    }
    var dict = (STRINGS[lang] && STRINGS[lang].origins) || STRINGS.en.origins || {};
    if (dict[branchKind]) {
      return dict[branchKind];
    }
    return String(branchKind).replace(/_/g, " ");
  }

  function syncIframeLang(frame, clickButton) {
    var targetLang = lang === "zh" ? "zh-CN" : "en";
    // embedded, the workbench's language is never stored (the engine viewer on this origin keeps its own)
    if (!(window.OSOPrefs && window.OSOPrefs.embedded())) {
      try {
        window.localStorage.setItem("opensci-viewer-lang", targetLang);
      } catch (_e) {
        // ignore storage restrictions
      }
    }
    if (!clickButton || !frame) {
      return;
    }
    try {
      var doc = frame.contentDocument;
      if (!doc) {
        return;
      }
      var langBtn = doc.getElementById("lang");
      if (langBtn) {
        var txt = (langBtn.textContent || "").trim();
        if ((lang === "en" && txt === "English") || (lang === "zh" && txt === "中文")) {
          langBtn.click();
        }
      }
    } catch (_e) {
      // ignore cross-document access error
    }
  }

  // The engine frames follow this page's resolved theme (Kit -> engine frame contract, engine-theme.js): the attribute
  // on the frame's <html> is set before its first paint by engine-theme.js and kept in step from here, in place (no
  // reload: the camera, the selection and the scene stay). An engine that themes its 3D scene says so
  // (__opensciViewer.themeSupport === 1: data-scene-theme="engine"); with one that does not, engine-theme.css themes
  // its panels and the scene keeps its document backdrop (data-scene-theme="document").
  function resolvedTheme() {
    var P = window.OSOPrefs;
    var v = P ? P.theme.resolved() : document.documentElement.getAttribute("data-os-optics-theme");
    return v === "dark" ? "dark" : "light";
  }

  function syncFrameTheme(frame) {
    if (!frame) {
      return;
    }
    var theme = resolvedTheme();
    try {
      var doc = frame.contentDocument;
      var root = doc && doc.documentElement;
      if (root && root.getAttribute("data-os-optics-theme") !== theme) {
        root.setAttribute("data-os-optics-theme", theme);
      }
      var win = frame.contentWindow;
      var v = win && win.__opensciViewer;
      if (v) {
        frame.setAttribute("data-scene-theme", v.themeSupport === 1 ? "engine" : "document");
      } else {
        frame.removeAttribute("data-scene-theme");
      }
    } catch (_e) {
      // ignore cross-document access error
    }
  }

  // A hidden pill carries no text and no tone: what a reader of the DOM (an agent, a screen reader, a text search)
  // finds is what the page shows, never the label of an earlier snapshot.
  function setPill(id, label, tone) {
    var node = el(id);
    if (!label) {
      node.textContent = "";
      node.className = "pill hidden";
      node.setAttribute("aria-hidden", "true");
      return;
    }
    node.textContent = label;
    node.className = "pill" + (tone ? " " + tone : "");
    node.removeAttribute("aria-hidden");
  }

  // The "syncing" overlay follows the same rule as the pills: hidden means empty.
  var updatingRevision = null;   // the revision the overlay names while it shows (a language switch writes it again)

  function showUpdating(revision) {
    var node = el("frame-updating");
    updatingRevision = revision;
    node.textContent = t("updatingRev", { rev: revision });
    node.classList.remove("hidden");
    node.removeAttribute("aria-hidden");
  }

  function hideUpdating() {
    var node = el("frame-updating");
    updatingRevision = null;
    node.textContent = "";
    node.classList.add("hidden");
    node.setAttribute("aria-hidden", "true");
  }

  function renderLiveBadge() {
    var node = el("badge-live");
    var txt = el("badge-live-text");
    var map = {
      live: { text: t("liveConnected"), tone: "ok" },
      connecting: { text: t("liveConnecting"), tone: "" },
      reconnecting: { text: t("liveReconnecting"), tone: "warn" },
      polling: { text: t("livePolling"), tone: "warn" },
      disconnected: { text: t("liveDisconnected"), tone: "err" }
    };
    var cfg = map[liveState] || map.connecting;
    txt.textContent = cfg.text;
    node.className = "pill pill-live" + (cfg.tone ? " " + cfg.tone : "");
  }

  function applyStaticLabels() {
    document.documentElement.lang = lang === "zh" ? "zh-CN" : "en";
    el("app-title").textContent = t("appTitle");
    document.title = t("appTitle");
    var backLive = document.getElementById("btn-back-live");
    if (backLive) {
      backLive.textContent = "\u2190 " + t("backToLive");
      backLive.title = t("backToLiveTitle");
    }
    var themeSel = document.getElementById("theme-select");
    if (themeSel) {
      themeSel.setAttribute("aria-label", t("themeLabel"));
      themeSel.title = t("themeLabel");
      for (var oi = 0; oi < themeSel.options.length; oi++) {
        var ov = themeSel.options[oi].value;
        themeSel.options[oi].textContent = t(ov === "light" ? "themeLight" : ov === "dark" ? "themeDark" : "themeSystem");
      }
      if (window.OSOPrefs) {
        themeSel.value = window.OSOPrefs.theme.pref();
      }
    }
    var langGroup = document.querySelector(".lang-switch");
    if (langGroup) {
      langGroup.setAttribute("aria-label", t("langLabel"));
    }
    el("badge-readonly").textContent = t("readOnly");
    el("lbl-scene-title").textContent = t("sceneTitle");
    syncFigure();
    // The geometry-only / schematic badges and the syncing overlay are labelled where they are shown
    // (commitSnapshotPanel, showUpdating): a hidden one keeps no text.
    el("lbl-exec-title").textContent = t("execTitle");
    el("lbl-power-title").textContent = t("powerTitle");
    el("lbl-targets-title").textContent = t("targetsTitle");
    el("lbl-quantities-title").textContent = t("quantitiesTitle");
    el("lbl-branches-title").textContent = t("branchesTitle");
    el("lbl-details-title").textContent = t("detailsTitle");
    el("btn-lang-en").classList.toggle("active", lang === "en");
    el("btn-lang-zh").classList.toggle("active", lang === "zh");
    el("btn-lang-en").setAttribute("aria-pressed", lang === "en" ? "true" : "false");
    el("btn-lang-zh").setAttribute("aria-pressed", lang === "zh" ? "true" : "false");
    renderLiveBadge();
  }

  function renderBannerError(envelope) {
    var box = el("banner-error");
    clear(box);
    var appEl = el("app");
    if (envelope && typeof envelope === "object") {
      appEl.setAttribute("data-status", String(envelope.status || ""));
      if (typeof envelope.state_seq === "number") {
        appEl.setAttribute("data-state-seq", String(envelope.state_seq));
      }
    }
    if (!envelope || envelope.status === "ok" || !envelope.error) {
      box.className = "banner hidden";
      return;
    }
    var isErr = envelope.status === "error";
    box.className = "banner " + (isErr ? "banner-error" : "banner-warning");
    var main = h("div", "banner-main");
    main.appendChild(h("span", "banner-tag", isErr ? t("errorTag") : t("waitingTag")));
    var msgText = t("cannotShow", { message: envelope.error.message || envelope.error.code || "" });
    var heldSnap = displayedSnapshot || envelope.last_valid_snapshot;
    if (heldSnap) {
      var holdKey = envelope.error.code === "RUN_INTEGRITY_FAILED" ? "waitingIntegrityHolding" : "waitingHolding";
      msgText = t(holdKey, { rev: heldSnap.revision });
    }
    main.appendChild(h("span", "", msgText));
    box.appendChild(main);
    if (envelope.error.code) {
      var codeSpan = h("span", "banner-code", envelope.error.code);
      codeSpan.title = envelope.error.message || "";
      box.appendChild(codeSpan);
    }
  }

  function renderNotices(snap) {
    var box = el("banner-notices");
    clear(box);
    var notices = snap.notices || [];
    notices.forEach(function (n) {
      var cls = n.level === "error" ? "banner-error" : (n.level === "warning" ? "banner-warning" : "banner-info");
      var tagText = n.level === "error" ? t("noticeTagErr") : (n.level === "warning" ? t("noticeTagWarn") : t("noticeTagInfo"));
      var row = h("div", "banner " + cls);
      var main = h("div", "banner-main");
      main.appendChild(h("span", "banner-tag", tagText));

      var dictNotices = (STRINGS[lang] && STRINGS[lang].notices) || {};
      var localized = dictNotices[n.code];
      // (the Engine's own error code of a Project it refused: one sentence for all of them)
      if (!localized && snap.project_check && n.code === snap.project_check.error_code) localized = dictNotices.PROJECT_CHECK_FAILED;
      if (lang === "en" && (n.observation_ids || n.target_ids)) localized = n.message;
      var displayMsg = n.message;
      if (localized) {
        var reasons = "";
        if (n.code === "STALE_RUN_MISMATCH") {
          reasons = ((snap.freshness && snap.freshness.reasons) || []).join(", ") || "PROJECT_CHANGED";
        } else if (n.code === "EXECUTION_PARTIAL") {
          reasons = ((snap.execution && snap.execution.budgets && snap.execution.budgets.exhausted) || []).join(", ") || "budget";
        }
        var parts = ((snap.scene && snap.scene.schematic_part_ids) || []).join(", ") || "—";
        var node = (new URLSearchParams(window.location.search).get("node") || "").slice(0, 12) || "—";
        displayMsg = localized.replace("{reasons}", reasons).replace("{parts}", parts).replace("{node}", node);
      }
      var affected = n.observation_ids || n.target_ids || [];
      if (affected.length) displayMsg += " " + affected.join(", ");
      main.appendChild(h("span", "", displayMsg));
      // the sentence is for the reader, the exact code beside it for a report
      if (n.code) {
        row.setAttribute("data-code", n.code);
        main.appendChild(h("span", "banner-code", n.code));
      }
      row.appendChild(main);
      // Keep per-plane and per-target guidance near its data and leave room for the scene on small screens.
      if (n.target_ids) el("targets-body").appendChild(row);
      else if (n.code === "UNTRACED_POWER_DIAGNOSTIC") el("quantities-body").appendChild(row);
      else if (n.observation_ids) el("execution-alerts").appendChild(row);
      else box.appendChild(row);
    });
  }

  function makeKpiTile(label, value, sub, tone) {
    var tile = h("div", "kpi-tile" + (tone ? " " + tone : ""));
    tile.appendChild(h("div", "kpi-label", label));
    var v = h("div", "kpi-value", value);
    v.title = value;
    tile.appendChild(v);
    if (sub) {
      var s = h("div", "kpi-sub", sub);
      s.title = sub;
      tile.appendChild(s);
    }
    return tile;
  }

  function renderExecutionCard(snap) {
    var kpis = el("execution-kpis");
    var alerts = el("execution-alerts");
    clear(kpis);
    clear(alerts);

    var exec = snap.execution;
    var integ = snap.integrity || {};
    var fresh = snap.freshness || {};
    var tsum = snap.target_summary || {};

    el("exec-subtitle").textContent = (snap.identity && snap.identity.engine_version)
      ? ("os-optics " + snap.identity.engine_version)
      : "";

    var execVal = t("notComputed");
    var execSub = snap.result_mode === "stale_run" ? t("freshHistorical") : t("geomOnlyBadge");
    var execTone = snap.result_mode === "stale_run" ? "warn" : "info";
    if (exec) {
      if (exec.outcome === "COMPLETED") {
        execVal = t("completeLabel");
        execTone = exec.in_model_scope === false ? "warn" : "ok";
        execSub = exec.in_model_scope === false ? t("outOfScope") : t("inScope");
      } else if (exec.outcome === "PARTIAL") {
        execVal = t("partialLabel");
        execTone = "warn";
        execSub = exec.in_model_scope === false ? t("outOfScope") : t("partialSub");
      } else {
        execVal = exec.outcome === "FAILED" ? t("failedLabel") : (exec.outcome || t("notRecorded"));
        execTone = exec.outcome ? "err" : "warn";
        execSub = exec.in_model_scope === false ? t("outOfScope") : t("inScope");
      }
    }
    kpis.appendChild(makeKpiTile(t("kpiExecution"), execVal, execSub, execTone));

    var reqCode = (exec && exec.requirement_outcome) || tsum.requirement_outcome || "NO_TARGETS";
    var reqVal = reqOutcomeLabel(reqCode);
    var reqTone = "";
    if (reqCode === "PASS") reqTone = "ok";
    else if (reqCode === "FAIL" || reqCode === "ERROR") reqTone = "err";
    else if (reqCode === "OUT_OF_MODEL") reqTone = "warn";
    else if (reqCode === "UNKNOWN" || reqCode === "INDETERMINATE" || reqCode === "STALE_RUN") reqTone = "warn";
    var reqSub = tsum.declared
      ? ((tsum.met ? tsum.met.length : 0) + "/" + (snap.targets ? snap.targets.length : 0) + " " + assessmentLabel("MET"))
      : t("noTargets");
    if (tsum.declared && snap.is_computed_result && targetsPowerOnly(snap)) {
      reqSub = t("powerMet", { n: (tsum.met || []).length + "/" + snap.targets.length });
      if (reqTone === "ok") reqTone = "";
    }
    if (!snap.is_computed_result && tsum.declared) {
      reqSub = t("targetsCountSub", { n: snap.targets ? snap.targets.length : 0 });
    }
    kpis.appendChild(makeKpiTile(t("kpiRequirements"), reqVal, reqSub, reqTone));

    var integVal = integ.checked ? (integ.consistent ? t("consistent") : t("integrityFailed")) : t("notChecked");
    var freshText = t("freshNoRun");
    if (fresh.state === "CURRENT") freshText = t("freshCurrent");
    else if (fresh.state === "HISTORICAL") freshText = t("freshHistorical");
    else if (fresh.state === "UNDETERMINED") freshText = t("freshUndetermined");
    else if (fresh.state === "RUN_ONLY") freshText = t("freshRunOnly");

    var intTone = "";
    if (integ.checked && !integ.consistent) intTone = "err";
    else if (fresh.state === "HISTORICAL" || fresh.state === "UNDETERMINED") intTone = "warn";
    else if (integ.consistent && (fresh.state === "CURRENT" || fresh.state === "RUN_ONLY")) intTone = "ok";
    kpis.appendChild(makeKpiTile(t("kpiIntegrity"), integVal, freshText, intTone));

    if (exec && exec.budgets && exec.budgets.exhausted && exec.budgets.exhausted.length) {
      alerts.appendChild(h("div", "inline-alert", t("exhaustedBudgets", { list: exec.budgets.exhausted.join(", ") })));
    }
    if (snap.project_check && snap.project_check.checked && snap.project_check.ok === false) {
      var problems = snap.project_check.problems || [];
      var alert = h("div", "inline-alert err", t("validationProblems", { count: problems.length || 1 }));
      // the first one in the Engine's words (it names the field), so a mistyped key is seen without opening the details
      if (problems.length && problems[0].message) alert.appendChild(h("div", "alert-problem", problems[0].message));
      alerts.appendChild(alert);
    }
  }

  function renderPowerLedger(snap) {
    var body = el("power-body");
    clear(body);

    var power = snap.power_ledger || {};
    if (!power.available) {
      // Withheld ledger (stale run, no run, configuration not in the run): no conserved/residual verdict either.
      setPill("badge-conserved", "", "");
      var isStale = power.reason === "STALE_RUN" || snap.result_mode === "stale_run";
      var box = h("div", "empty-state" + (isStale ? " warn" : ""));
      var msg = power.reason === "NO_RUN"
        ? t("powerUnavailableNoRun")
        : (power.reason === "CONFIGURATION_NOT_IN_RUN"
          ? t("powerUnavailableConfigNotInRun")
          : (isStale ? t("powerUnavailableStale") : t("powerUnavailableOther")));
      box.appendChild(h("div", "", msg));
      if (power.reason === "NO_RUN" && snap.source && snap.source.input_path) {
        var fileName = snap.source.input_path.split("/").pop() || "project.json";
        box.appendChild(h("div", "subline", t("tryEvaluateHint")));
        box.appendChild(h("code", "empty-cmd", "os-optics-kit view " + fileName + " --evaluate"));
      }
      body.appendChild(box);
      return;
    }

    if (power.conserved === true) {
      setPill("badge-conserved", t("conservedYes"), "ok");
    } else if (power.conserved === false) {
      setPill("badge-conserved", t("conservedNo"), "warn");
    } else {
      setPill("badge-conserved", "", "");
    }

    var hero = h("div", "power-hero");
    var sIn = h("div", "power-stat");
    sIn.appendChild(h("div", "power-stat-label", t("totalInput")));
    var vIn = h("div", "power-stat-val", formatPower(power.total_input_W));
    vIn.title = formatExactWatts(power.total_input_W);
    sIn.appendChild(vIn);
    hero.appendChild(sIn);

    var sRes = h("div", "power-stat");
    sRes.appendChild(h("div", "power-stat-label", t("residualPower")));
    var vRes = h("div", "power-stat-val", formatPower(power.residual_W));
    vRes.title = formatExactWatts(power.residual_W);
    sRes.appendChild(vRes);
    hero.appendChild(sRes);
    body.appendChild(hero);

    var channels = (power.channels || []).slice().sort(function (a, b) {
      return (b.power_W || 0) - (a.power_W || 0);
    });
    if (channels.length) {
      var track = h("div", "power-bar-track");
      channels.forEach(function (c, idx) {
        var frac = c.fraction_of_input;
        if (frac === null || frac === undefined || frac <= 0) {
          return;
        }
        var seg = h("div", "power-bar-seg");
        seg.style.width = Math.max(frac * 100, 0.8).toFixed(3) + "%";
        seg.style.background = channelColor(c.channel, idx);
        seg.title = channelLabel(c.channel) + ": " + formatPower(c.power_W) + " (" + (frac * 100).toFixed(2) + "%)";
        track.appendChild(seg);
      });
      body.appendChild(track);
    }

    var wrap = h("div", "table-wrap");
    var table = document.createElement("table");
    var thead = document.createElement("thead");
    var trh = document.createElement("tr");
    trh.appendChild(h("th", "", t("colChannel")));
    trh.appendChild(h("th", "num", t("colPower")));
    trh.appendChild(h("th", "num", t("colShare")));
    thead.appendChild(trh);
    table.appendChild(thead);

    var tbody = document.createElement("tbody");
    channels.forEach(function (c, idx) {
      var tr = document.createElement("tr");
      var tdCh = document.createElement("td");
      var chWrap = h("div", "channel-cell");
      var dot = h("span", "swatch");
      dot.style.background = channelColor(c.channel, idx);
      chWrap.appendChild(dot);
      chWrap.appendChild(channelCell(c.channel));
      tdCh.appendChild(chWrap);
      tr.appendChild(tdCh);

      var tdPow = h("td", "num", formatPower(c.power_W));
      tdPow.title = formatExactWatts(c.power_W);
      tr.appendChild(tdPow);

      var pct = (c.fraction_of_input !== null && c.fraction_of_input !== undefined)
        ? (c.fraction_of_input * 100).toFixed(2) + "%"
        : "—";
      tr.appendChild(h("td", "num", pct));
      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    wrap.appendChild(table);
    body.appendChild(wrap);

    var byEl = power.by_element || [];
    if (byEl.length) {
      var det = h("details", "sub-details");
      det.appendChild(h("summary", "", t("byElementSummary") + " (" + byEl.length + ")"));
      var eWrap = h("div", "table-wrap");
      var eTable = document.createElement("table");
      var eThead = document.createElement("thead");
      var eTrh = document.createElement("tr");
      eTrh.appendChild(h("th", "", t("colElement")));
      eTrh.appendChild(h("th", "", t("colChannel")));
      eTrh.appendChild(h("th", "num", t("colPower")));
      eThead.appendChild(eTrh);
      eTable.appendChild(eThead);
      var eTbody = document.createElement("tbody");
      byEl.forEach(function (row) {
        var tr = document.createElement("tr");
        var elemId = row.element_id || row.surface_id || row.instance_id || "—";
        tr.appendChild(h("td", "mono", elemId));
        var tdSink = document.createElement("td");
        tdSink.appendChild(channelCell(row.channel || row.sink));
        tr.appendChild(tdSink);
        var pw = row.power_W !== undefined ? row.power_W : row.total_power_W;
        var tdP = h("td", "num", formatPower(pw));
        tdP.title = formatExactWatts(pw);
        tr.appendChild(tdP);
        eTbody.appendChild(tr);
      });
      eTable.appendChild(eTbody);
      eWrap.appendChild(eTable);
      det.appendChild(eWrap);
      body.appendChild(det);
    }
  }

  function targetsPowerOnly(snap) {
    return snap.targets && snap.targets.length && snap.targets.every(function (x) { return x.metric === "power_W"; });
  }

  function renderTargets(snap) {
    var body = el("targets-body");
    var summaryPills = el("targets-summary-pills");
    clear(body);
    clear(summaryPills);

    var targets = snap.targets || [];
    if (targetsPowerOnly(snap)) body.appendChild(h("div", "muted", t("powerScope")));
    var tsum = snap.target_summary || {};
    if (snap.is_computed_result && tsum.declared) {
      var metN = (tsum.met || []).length;
      var unmetN = (tsum.unmet || []).length;
      var indN = (tsum.indeterminate || []).length;
      if (metN) summaryPills.appendChild(h("span", "pill ok", metN + " " + assessmentLabel("MET")));
      if (unmetN) summaryPills.appendChild(h("span", "pill err", unmetN + " " + assessmentLabel("UNMET")));
      if (indN) summaryPills.appendChild(h("span", "pill warn", indN + " " + assessmentLabel("INDETERMINATE")));
    }

    if (!targets.length) {
      body.appendChild(h("div", "muted", t("noTargets")));
      return;
    }

    var wrap = h("div", "table-wrap");
    var table = document.createElement("table");
    var thead = document.createElement("thead");
    var trh = document.createElement("tr");
    trh.appendChild(h("th", "", t("colTarget")));
    trh.appendChild(h("th", "", t("colAssessment")));
    trh.appendChild(h("th", "num", t("colValue")));
    thead.appendChild(trh);
    table.appendChild(thead);

    var tbody = document.createElement("tbody");
    targets.forEach(function (row) {
      var tr = document.createElement("tr");

      var tdId = document.createElement("td");
      tdId.appendChild(h("div", "mono", row.target_id || "—"));
      var metaParts = [];
      if (row.metric) metaParts.push(row.metric);
      if (row.observation_id) metaParts.push("@" + row.observation_id);
      if (metaParts.length) {
        tdId.appendChild(h("span", "subline", metaParts.join(" · ")));
      }
      tr.appendChild(tdId);

      var tdAss = document.createElement("td");
      var code = row.assessment || row.status || "NOT_COMPUTED";
      tdAss.appendChild(h("span", "pill " + assessmentTone(code), assessmentLabel(code)));
      if (row.quantity_state && row.quantity_state !== "KNOWN" && row.quantity_state !== "UNCOMPUTED") {
        tdAss.appendChild(h("span", "subline", qtyStateLabel(row.quantity_state)));
      }
      if (row.message) tdAss.title = row.message;
      if (row.issue_codes && row.issue_codes.length && code !== "MET") {
        row.issue_codes.forEach(function (issue) {
          var cell = codeCell(issueLabel(issue), issue);
          cell.className = "subline";
          tdAss.appendChild(cell);
        });
      }
      tr.appendChild(tdAss);

      var tdVal = h("td", "num");
      tdVal.appendChild(h("div", "", row.value !== null && row.value !== undefined ? formatNumber(row.value, row.unit) : "—"));
      var bStr = formatBounds(row.bounds, row.unit);
      if (bStr) {
        tdVal.appendChild(h("span", "subline", bStr));
      }
      tr.appendChild(tdVal);

      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    wrap.appendChild(table);
    body.appendChild(wrap);
  }

  function renderQuantities(snap) {
    var body = el("quantities-body");
    clear(body);
    var quantities = snap.quantities || [];
    el("quantities-count").textContent = quantities.length ? String(quantities.length) : "";

    if (!quantities.length) {
      body.appendChild(h("div", "muted", t("noQuantities")));
      return;
    }

    var wrap = h("div", "table-wrap");
    var table = document.createElement("table");
    var thead = document.createElement("thead");
    var trh = document.createElement("tr");
    trh.appendChild(h("th", "", t("colPlane")));
    trh.appendChild(h("th", "", t("colState")));
    trh.appendChild(h("th", "num", t("colTotalPower")));
    trh.appendChild(h("th", "num", t("colCompleteness")));
    thead.appendChild(trh);
    table.appendChild(thead);

    var tbody = document.createElement("tbody");
    quantities.forEach(function (q) {
      var tr = document.createElement("tr");
      tr.appendChild(h("td", "mono", q.observation_id || "—"));

      var tdState = document.createElement("td");
      var qState = q.quantity_state || (snap.is_computed_result ? "UNKNOWN" : "UNCOMPUTED");
      tdState.appendChild(h("span", "pill " + qtyStateTone(qState), qtyStateLabel(qState)));
      if (q.message) tdState.title = q.message;
      tr.appendChild(tdState);

      var tdPow = h("td", "num");
      tdPow.appendChild(h("div", "", formatPower(q.total_power_W)));
      if (q.total_power_W !== null && q.total_power_W !== undefined) {
        tdPow.title = formatExactWatts(q.total_power_W);
      }
      if (q.power_lower_bound_W !== null && q.power_lower_bound_W !== undefined) {
        tdPow.appendChild(h("span", "subline", t("lowerBoundFmt", { val: formatPower(q.power_lower_bound_W) })));
      }
      if (!q.power_complete && q.power_upper_bound_W !== null && q.power_upper_bound_W !== undefined) {
        tdPow.appendChild(h("span", "subline", t("upperBoundFmt", { val: formatPower(q.power_upper_bound_W) })));
      }
      tr.appendChild(tdPow);

      var tdComp = h("td", "num");
      if (!snap.is_computed_result || qState === "NOT_COMPUTED") {
        tdComp.appendChild(h("span", "muted", t("uncomputedTag")));
      } else if (q.power_complete) {
        tdComp.appendChild(h("span", "", t("completeTag")));
      } else {
        tdComp.appendChild(h("span", "", qState === "BOUNDED" ? t("boundedTag") : t("incompleteTag")));
        if (q.untraced_power_W !== null && q.untraced_power_W !== undefined && q.untraced_power_W > 0) {
          tdComp.appendChild(h("span", "subline", t("untracedFmt", { val: formatPower(q.untraced_power_W) })));
          var parts = q.untraced_power_parts;
          if (parts && parts.usage === "DIAGNOSTIC_ONLY") {
            tdComp.appendChild(h("span", "subline", t("unknownFateFmt", { val: formatPower(parts.unknown_fate_W) })));
            tdComp.appendChild(h("span", "subline", t("crossingsFmt", { val: formatPower(parts.followed_crossings_W) })));
          }
        }
      }
      tr.appendChild(tdComp);

      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    wrap.appendChild(table);
    body.appendChild(wrap);
  }

  function renderBranches(snap) {
    var body = el("branches-body");
    var chips = el("scene-branch-chips");
    clear(body);
    clear(chips);

    var branches = snap.branches || [];
    el("branches-count").textContent = branches.length ? String(branches.length) : "";

    if (!branches.length) {
      body.appendChild(h("div", "muted", snap.is_computed_result ? t("noBranchesComputed") : t("noBranchesPreview")));
      chips.appendChild(h("span", "muted", snap.is_computed_result ? t("noBranchesComputed") : t("noRaysPreview")));
      return;
    }

    branches.slice(0, 6).forEach(function (b) {
      var chip = h("span", "branch-chip");
      var dot = h("span", "swatch");
      dot.style.background = rgbCss(b.display_rgb);
      chip.appendChild(dot);
      chip.appendChild(h("span", "branch-chip-id", b.path_id || "—"));
      chip.appendChild(h("span", "", formatPower(b.final_power_W)));
      if (b.termination) {
        chip.title = b.termination;
        chip.appendChild(h("span", "muted", "· " + channelLabel(b.termination)));
      }
      chips.appendChild(chip);
    });
    if (branches.length > 6) {
      chips.appendChild(h("span", "muted", "+" + (branches.length - 6)));
    }

    var wrap = h("div", "table-wrap");
    var table = document.createElement("table");
    var thead = document.createElement("thead");
    var trh = document.createElement("tr");
    trh.appendChild(h("th", "", t("colBranch")));
    trh.appendChild(h("th", "", t("colOrigin")));
    trh.appendChild(h("th", "num", t("colFinalPower")));
    trh.appendChild(h("th", "", t("colTermination")));
    thead.appendChild(trh);
    table.appendChild(thead);

    var tbody = document.createElement("tbody");
    branches.forEach(function (b) {
      var tr = document.createElement("tr");

      var tdId = document.createElement("td");
      var idWrap = h("div", "channel-cell");
      var dot = h("span", "swatch");
      dot.style.background = rgbCss(b.display_rgb);
      idWrap.appendChild(dot);
      var idTxt = h("div");
      idTxt.appendChild(h("span", "mono", b.path_id || "—"));
      if (b.wavelength_nm !== null && b.wavelength_nm !== undefined) {
        idTxt.appendChild(h("span", "subline", formatNumber(b.wavelength_nm, "nm")));
      }
      idWrap.appendChild(idTxt);
      tdId.appendChild(idWrap);
      tr.appendChild(tdId);

      tr.appendChild(h("td", "", formatOrigin(b.branch_kind)));

      var tdPow = h("td", "num", formatPower(b.final_power_W));
      tdPow.title = formatExactWatts(b.final_power_W);
      tr.appendChild(tdPow);

      var tdEnd = document.createElement("td");
      tdEnd.appendChild(channelCell(b.termination));
      tr.appendChild(tdEnd);
      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    wrap.appendChild(table);
    body.appendChild(wrap);
  }

  // The conversations that committed a design-tree node, by its recorded provenance (tree_source.py "provenance":
  // {conversations, records}); the page's own scope key names "this conversation" (session and lineage).
  function conversationText(provenance) {
    var roots = (provenance && provenance.conversations) || [];
    if (!roots.length) return t("noRecordedConversation");
    var own = [];
    try {
      var params = new URLSearchParams(window.location.search);
      own = params.getAll("session").concat(params.getAll("lineage"));
    } catch (_e) {
      own = [];
    }
    var records = (provenance && provenance.records) || [];
    return roots.map(function (root) {
      var names = [];
      records.forEach(function (r) {
        var a = r && r.actor;
        var name = a && a.root === root ? (a.name || a.preset) : null;
        if (name && names.indexOf(name) < 0) names.push(name);
      });
      return (own.indexOf(root) >= 0 ? t("thisConversation") : t("otherConversation")) + " · " + String(root).slice(0, 24) +
        (names.length ? " · " + names.join(", ") : "");
    }).join("; ");
  }

  function renderDetails(snap, envelope) {
    var body = el("details-body");
    clear(body);

    var src = snap.source || {};
    var id = snap.identity || {};
    var scene = snap.scene || {};
    var evalInfo = src.evaluation || {};
    el("details-hint").textContent = shortHash(id.project_hash || snap.snapshot_id);

    var kv = h("div", "kv-list");
    var pairs = [
      [t("detailSnapshotId"), snap.snapshot_id || "—"],
      [t("detailInputPath"), src.input_path || "—"],
      [t("detailProjectPath"), src.project_path || "—"],
      [t("detailRunDir"), src.run_dir || "—"]
    ];
    if (src.root_run_dir && src.root_run_dir !== src.run_dir) {
      pairs.push([t("detailRootRunDir"), src.root_run_dir]);
    }
    if (src.configuration_id) {
      var cfgText = src.configuration_id;
      if (src.available_configurations && src.available_configurations.length) {
        cfgText += " (" + src.available_configurations.join(", ") + ")";
      }
      pairs.push([t("detailConfig"), cfgText]);
    }
    pairs.push([t("detailEvalMode"), evalInfo.mode === "explicit_local_temp" ? t("evalModeTemp") : t("evalModeNone")]);
    if (scene.ray_data_mode) {
      var crossingInfo = scene.crossing_table_available
        ? (scene.ray_data_mode + " (" + scene.crossing_row_count + " " + t("crossingsUnit") + ")")
        : (scene.ray_data_mode + " (" + t("summaryRaysTag") + ")");
      pairs.push([t("detailRayDataMode"), crossingInfo]);
    }
    if (scene.geometry_sources && scene.geometry_sources.length) {
      pairs.push([t("detailGeometrySources"), scene.geometry_sources.join(", ")]);
    }
    if (scene.schematic_part_ids && scene.schematic_part_ids.length) {
      pairs.push([t("detailSchematicParts"), scene.schematic_part_ids.join(", ")]);
    }
    if (scene.view_placeholder_part_ids && scene.view_placeholder_part_ids.length) {
      pairs.push([t("detailPlaceholderParts"), scene.view_placeholder_part_ids.join(", ")]);
    }
    pairs.push([t("detailProjectHash"), id.project_hash || "—"]);
    if (id.root_project_hash && id.root_project_hash !== id.project_hash) {
      pairs.push([t("detailRootProjectHash"), id.root_project_hash]);
    }
    pairs.push([t("detailInputHash"), id.engine_input_hash || "—"]);
    pairs.push([t("detailResultHash"), id.result_hash || "—"]);
    pairs.push([t("detailSceneHash"), id.scene_content_hash || "—"]);
    pairs.push([t("detailVersions"), "kit " + (id.kit_version || "—") + " · os-optics " + (id.engine_version || "—")]);
    var tree = envelope && envelope.tree;
    if (tree && typeof tree.node_id === "string") {
      pairs.push([t("detailConversation"), conversationText(tree.provenance), "conversation"]);
    }

    pairs.forEach(function (pair) {
      kv.appendChild(h("div", "kv-key", pair[0]));
      var val = h("div", "kv-val", pair[1]);
      if (pair[2]) val.setAttribute("data-detail", pair[2]);
      kv.appendChild(val);
    });
    body.appendChild(kv);

    if (snap.historical_run) {
      var hist = snap.historical_run;
      var hBox = h("div", "historical-box");
      hBox.appendChild(h("h4", "", t("historicalTitle")));
      var hKv = h("div", "kv-list");
      [
        [t("detailRunDir"), hist.run_dir || "—"],
        [t("detailProjectHash"), hist.project_hash || "—"],
        [t("detailInputHash"), hist.engine_input_hash || "—"],
        [t("historicalReasons"), (hist.freshness_reasons || []).join(", ") || "—"]
      ].forEach(function (pair) {
        hKv.appendChild(h("div", "kv-key", pair[0]));
        hKv.appendChild(h("div", "kv-val", pair[1]));
      });
      hBox.appendChild(hKv);
      body.appendChild(hBox);
    }

    if (snap.project_check && snap.project_check.problems && snap.project_check.problems.length) {
      var pBox = h("div", "historical-box");
      pBox.appendChild(h("h4", "", t("problemsTitle")));
      snap.project_check.problems.forEach(function (prob) {
        var line = typeof prob === "string" ? prob : JSON.stringify(prob);
        pBox.appendChild(h("div", "mono", line));
      });
      body.appendChild(pBox);
    }

    var stampParts = ["Rev #" + snap.revision];
    if (id.project_hash) stampParts.push("proj " + shortHash(id.project_hash));
    if (id.result_hash) stampParts.push("res " + shortHash(id.result_hash));
    if (id.scene_content_hash) stampParts.push("scene " + shortHash(id.scene_content_hash));
    if (envelope && envelope.server && envelope.server.engine_version) {
      stampParts.push("os-optics " + envelope.server.engine_version);
    }
    el("binding-stamp").textContent = stampParts.join(" · ");
  }

  function formatSceneMeta(scene) {
    var branchCount = scene.branch_count !== undefined && scene.branch_count !== null
      ? scene.branch_count
      : (scene.beam_count || 0);
    var drawableCount = scene.drawable_ray_count !== undefined && scene.drawable_ray_count !== null
      ? scene.drawable_ray_count
      : (scene.ray_count || 0);
    var parts = [
      (scene.part_count || 0) + " " + t("partsUnit"),
      branchCount + " " + t("branchesUnit"),
      drawableCount + " " + t("drawableRaysUnit")
    ];
    if (!scene.geometry_only) {
      if (scene.crossing_table_available && scene.crossing_row_count !== null && scene.crossing_row_count !== undefined) {
        parts.push(scene.crossing_row_count + " " + t("crossingsUnit"));
      } else if (scene.ray_data_mode === "summary") {
        parts.push(t("summaryRaysTag"));
      }
    }
    return parts.join(" · ");
  }

  function boolAttr(value) {
    return value === true ? "true" : (value === false ? "false" : "");
  }

  // Machine-readable state of the shown snapshot on #app, each attribute the value of the same field of /api/snapshot
  // ("" where that field is null or absent), so an agent reads what the page shows without parsing localized text.
  function setStateAttributes(appEl, snap) {
    var s = snap || {};
    var fresh = s.freshness || {};
    var power = s.power_ledger || {};
    var scene = s.scene || {};
    var exec = s.execution || {};
    var identity = s.identity || {};
    var attrs = {
      "data-result-mode": s.result_mode || "",
      "data-computed": snap ? boolAttr(s.is_computed_result === true) : "",
      "data-freshness": fresh.checked ? String(fresh.state || "") : "",
      "data-project-hash": identity.project_hash || "",
      "data-execution-outcome": exec.outcome || "",
      "data-requirement-outcome": exec.requirement_outcome || ((s.target_summary || {}).requirement_outcome) || "",
      "data-power-available": snap ? boolAttr(power.available === true) : "",
      "data-power-conserved": power.available ? boolAttr(power.conserved) : "",
      "data-branch-count": snap ? String((s.branches || []).length) : "",
      "data-geometry-only": snap ? boolAttr(scene.geometry_only === true) : "",
      "data-drawable-ray-count": (snap && typeof scene.drawable_ray_count === "number") ? String(scene.drawable_ray_count) : ""
    };
    Object.keys(attrs).forEach(function (name) {
      appEl.setAttribute(name, attrs[name]);
    });
  }

  // The newest envelope can be ahead of the visible image. Use only the committed frame,
  // and never offer the last valid snapshot held on screen after an input error.
  var figureButton = el("open-figure");
  function figureScene() {
    var snap = displayedSnapshot, frame = getActiveFrame();
    if (!displayedSnapshotId || !snap || snap.snapshot_id !== displayedSnapshotId ||
        !latestStatusEnvelope || latestStatusEnvelope.status !== "ok" ||
        !latestStatusEnvelope.snapshot || !latestStatusEnvelope.snapshot.is_computed_result ||
        snap.is_computed_result !== true || snap.result_mode !== "computed_run" ||
        !snap.scene || snap.scene.geometry_only || !snap.scene.engine_view_url ||
        frame.dataset.snapshotId !== displayedSnapshotId || frame.getAttribute("src") !== snap.scene.engine_view_url) {
      return null;
    }
    try {
      var viewer = frame.contentWindow.__opensciViewer;
      var doc = viewer && viewer.doc;
      var hash = snap.scene.scene_content_hash || (snap.identity && snap.identity.scene_content_hash);
      if (hash && (!doc || !doc.identity || doc.identity.scene_content_hash !== hash)) return null;
      return doc;
    } catch (_e) {
      return null;
    }
  }
  function syncFigure() {
    window.OSOFigure?.check?.();
    figureButton.hidden = !(window.OSOFigure && window.OSOFigure.open);
    figureButton.disabled = figureButton.hidden || !figureScene();
    figureButton.querySelector("span").textContent = t("figure");
    figureButton.setAttribute("aria-label", t("figure"));
    figureButton.title = t(figureButton.disabled ? "figureWaiting" : "figureReady");
  }
  function figureResult() {
    var doc = figureScene();
    if (!doc) return null;
    var source = displayedSnapshot.source || {};
    var name = (source.run_dir || source.input_path || "").split(/[\\/]/).pop().replace(/\.json$/i, "");
    return { scene: doc, name: name.slice(0, 64) || "os-optics" };
  }
  figureButton.addEventListener("click", function () {
    var result = figureResult();
    if (!result) { syncFigure(); return; }
    window.OSOFigure.open({ ...result, latest: figureResult });
  });

  function commitSnapshotPanel(snap) {
    displayedSnapshot = snap;
    displayedSnapshotId = snap ? (snap.snapshot_id || null) : null;
    syncFigure();

    var appEl = el("app");
    appEl.setAttribute("data-revision", String(snap ? snap.revision : (latestStatusEnvelope ? (latestStatusEnvelope.revision || 0) : 0)));
    appEl.setAttribute("data-snapshot-id", displayedSnapshotId || "");

    setPill("badge-rev", "Rev #" + (snap ? snap.revision : (latestStatusEnvelope ? (latestStatusEnvelope.revision || 0) : 0)), "pill-mono");
    setStateAttributes(appEl, snap);

    if (!snap) {
      setPill("badge-mode", t("modeNone"), "warn");
      setPill("badge-freshness", "", "");
      setPill("badge-geom-only", "", "");
      setPill("badge-schematic", "", "");
      renderBannerError(latestStatusEnvelope);
      return;
    }

    if (snap.result_mode === "computed_run") {
      setPill("badge-mode", t("modeComputed"), "ok");
    } else if (snap.result_mode === "stale_run") {
      setPill("badge-mode", t("modeStale"), "warn");
    } else {
      setPill("badge-mode", t("modePreview"), "info");
    }

    var fresh = snap.freshness || {};
    if (fresh.checked) {
      var fLabel = fresh.state === "CURRENT" ? t("freshCurrent")
        : (fresh.state === "HISTORICAL" ? t("freshHistorical") : t("freshUndetermined"));
      setPill("badge-freshness", fLabel, fresh.state === "CURRENT" ? "ok" : "warn");
    } else {
      setPill("badge-freshness", "", "");
    }

    var rawPath = (snap.source && snap.source.input_path) || "";
    var srcEl = el("source-path");
    srcEl.title = rawPath;
    var segs = rawPath.split("/").filter(Boolean);
    srcEl.textContent = segs.length > 2 ? "…/" + segs.slice(-2).join("/") : rawPath;

    var scene = snap.scene || {};
    setPill("badge-geom-only", scene.geometry_only ? t("geomOnlyBadge") : "", "pill-info");
    setPill("badge-schematic", scene.has_schematic_geometry ? t("schematicBadge") : "", "pill-warn");
    el("scene-meta").textContent = formatSceneMeta(scene);

    renderExecutionCard(snap);
    renderPowerLedger(snap);
    renderTargets(snap);
    renderQuantities(snap);
    renderNotices(snap);
    renderBranches(snap);
    renderDetails(snap, latestStatusEnvelope);
    // Always apply status banner from latestStatusEnvelope (never from a historical staged envelope!).
    renderBannerError(latestStatusEnvelope);
  }

  function stopPendingPoll() {
    if (pendingPollTimer !== null) {
      window.clearInterval(pendingPollTimer);
      pendingPollTimer = null;
    }
  }

  function scheduleFreshRetry() {
    if (retryFetchTimer !== null) {
      return;
    }
    var delay = Math.min(RETRY_MAX_MS, RETRY_BASE_MS * Math.pow(2, Math.max(0, abandonedFrames - 1)));
    retryFetchTimer = window.setTimeout(function () {
      retryFetchTimer = null;
      fetchSnapshot();
    }, delay);
  }

  function pumpQueuedSnapshot() {
    if (stagingSnapshot !== null || queuedSnapshot === null) {
      return;
    }
    var next = queuedSnapshot;
    queuedSnapshot = null;
    if (next.snapshot_id === displayedSnapshotId) {
      hideUpdating();
      commitSnapshotPanel(next);
      return;
    }
    startStaging(next);
  }

  // ---------------------------------------------------------------------------------------------- camera carry-over
  //
  // Every snapshot is drawn in a fresh engine frame, and the engine page always starts on its own "iso" preset, which
  // it derives from the scene's beams and fit box: a geometry-only view (stale run, no run) and a traced view of the
  // same layout therefore start from different cameras. The page instead keeps the camera the reader is looking
  // through: at each swap the outgoing frame's camera (projection, eye, target, screen up, extent) is applied to the
  // incoming frame before it becomes visible. A camera the reader never moved shows the whole design; when the new
  // revision's design fills another box, it keeps its line of sight and is framed on that box. Fit, Fit all, Reset and
  // the view buttons still reframe on request. The first frame keeps the engine's own framing. Everything read here is
  // guarded: a frame without a working viewer falls back to the engine's default view.
  function vecArray(v) {
    return (v && typeof v.toArray === "function") ? v.toArray() : null;
  }

  function finiteArray(a, n) {
    if (!a || a.length !== n) {
      return false;
    }
    for (var i = 0; i < n; i++) {
      if (typeof a[i] !== "number" || !isFinite(a[i])) {
        return false;
      }
    }
    return true;
  }

  // Two fit boxes agree when their corners do, within a thousandth of the first one's diagonal.
  function sameBox(a, b) {
    var tolerance = a.min.distanceTo(a.max) / 1000;
    return a.min.distanceTo(b.min) <= tolerance && a.max.distanceTo(b.max) <= tolerance;
  }

  // Whether a camera framed on `box` still shows the whole design of the frame `v`. A geometry-only view has a smaller
  // fit box than the traced view of the same design (it leaves out the source): between the two, containing it is
  // enough, so withholding the rays and showing them again does not move the camera.
  function stillFramed(box, boxTraced, v) {
    if (boxTraced === isTraced(v)) {
      return sameBox(box, v.focusBox);
    }
    var margin = box.min.distanceTo(box.max) / 1000;
    return box.clone().expandByScalar(margin).containsBox(v.focusBox);
  }

  function isTraced(v) {
    return !!(v.doc && Array.isArray(v.doc.beams) && v.doc.beams.length);
  }

  function captureCameraPose(frame) {
    try {
      var win = frame && frame.contentWindow;
      var v = win && win.__opensciViewer;
      if (!v || !v.camera || !v.controls || !v.controls.target) {
        return null;
      }
      var cam = v.camera;
      var pose = {
        orthographic: !!cam.isOrthographicCamera,
        position: vecArray(cam.position),
        target: vecArray(v.controls.target),
        up: vecArray(cam.up),
        near: cam.near,
        far: cam.far,
        zoom: cam.zoom,
        view: v.currentView || null,
        auto_frame: null
      };
      if (!finiteArray(pose.position, 3) || !finiteArray(pose.target, 3) || !finiteArray(pose.up, 3)) {
        return null;
      }
      if (pose.orthographic) {
        pose.top = cam.top;
        pose.bottom = cam.bottom;
        pose.left = cam.left;
        pose.right = cam.right;
      }
      var af = v.autoFrame;
      if (af && af.dir && af.up && af.box && af.box.min && af.box.max) {
        // Not moved by the reader since the view was framed: keep it framed on the same box when the area resizes.
        pose.auto_frame = {
          dir: vecArray(af.dir),
          up: vecArray(af.up),
          min: vecArray(af.box.min),
          max: vecArray(af.box.max),
          aim: af.aim ? vecArray(af.aim) : null,
          // framed on the whole design (not on chosen parts): from which kind of view its box is, else null
          whole: af.box.whole || (v.focusBox && sameBox(af.box, v.focusBox) ? { traced: isTraced(v) } : null)
        };
      }
      return pose;
    } catch (_e) {
      return null;
    }
  }

  function applyCameraPose(frame, pose) {
    if (!pose) {
      return false;
    }
    try {
      var win = frame && frame.contentWindow;
      var v = win && win.__opensciViewer;
      if (!v || !v.perspective || !v.orthographic || !v.controls || typeof v.useCamera !== "function") {
        return false;
      }
      var cam = pose.orthographic ? v.orthographic : v.perspective;
      v.useCamera(cam);
      cam.up.fromArray(pose.up);
      // OrbitControls take their rotation basis from camera.up when created: new up (or camera) -> new controls.
      if (typeof v.makeControls === "function"
          && (!v.controlsUp || !cam.up.equals(v.controlsUp) || v.controls.object !== cam)) {
        v.makeControls();
      }
      v.controls.target.fromArray(pose.target);
      cam.position.fromArray(pose.position);
      if (pose.near > 0 && pose.far > pose.near) {
        cam.near = pose.near;
        cam.far = pose.far;
      }
      if (pose.orthographic && pose.top > 0) {
        cam.top = pose.top;
        cam.bottom = pose.bottom;
        cam.left = pose.left;
        cam.right = pose.right;
      }
      if (pose.zoom > 0) {
        cam.zoom = pose.zoom;
      }
      cam.updateProjectionMatrix();
      v.controls.update();
      v.autoFrame = null;
      var af = pose.auto_frame;
      if (af && finiteArray(af.dir, 3) && finiteArray(af.up, 3) && finiteArray(af.min, 3) && finiteArray(af.max, 3)
          && v.focusBox && typeof v.focusBox.clone === "function") {
        var box = v.focusBox.clone();
        box.min.fromArray(af.min);
        box.max.fromArray(af.max);
        v.autoFrame = {
          dir: cam.position.clone().fromArray(af.dir),
          up: cam.position.clone().fromArray(af.up),
          box: box,
          aim: finiteArray(af.aim, 3) ? cam.position.clone().fromArray(af.aim) : null
        };
        box.whole = af.whole;   // on the box: the engine keeps it when it frames the view again after a resize
        if (af.whole && !stillFramed(box, af.whole.traced, v) && typeof v.frame === "function") {
          var preset = v.autoFrame.aim && v.doc && v.doc.camera_presets && v.doc.camera_presets[pose.view];
          if (preset && finiteArray(preset.target_mm, 3)) {
            v.autoFrame.aim.fromArray(preset.target_mm);
          }
          v.frame(v.autoFrame.dir, v.autoFrame.up, v.focusBox, v.autoFrame.aim);
        }
      }
      v.currentView = pose.view;
      var doc = frame.contentDocument;
      if (doc) {
        doc.querySelectorAll("#views button, #planes button").forEach(function (b) {
          b.classList.toggle("active", !!pose.view && b.dataset.view === pose.view);
        });
      }
      if (typeof v.renderNow === "function") {
        v.renderNow();
      } else if (typeof v.requestRender === "function") {
        v.requestRender();
      }
      return true;
    } catch (_e) {
      return false;
    }
  }

  function startStaging(snap) {
    stopPendingPoll();
    var myToken = ++transitionToken;
    var expectedSnapshotId = snap.snapshot_id;
    stagingSnapshot = snap;
    var expectedSceneHash = (snap.scene && snap.scene.scene_content_hash) || (snap.identity && snap.identity.scene_content_hash) || null;
    var url = snap.scene && snap.scene.engine_view_url;

    if (!url) {
      stagingSnapshot = null;
      commitSnapshotPanel(snap);
      pumpQueuedSnapshot();
      return;
    }

    showUpdating(snap.revision);

    var staging = getStagingFrame();
    var oldActive = getActiveFrame();
    syncIframeLang(staging, false);
    syncFrameTheme(staging);

    function finishCommit() {
      if (myToken !== transitionToken) {
        return;
      }
      stopPendingPoll();
      syncIframeLang(staging, true);
      syncFrameTheme(staging);

      // The reader's camera, read at the moment of the swap (an orbit made while this scene loaded is kept), is the
      // camera of the incoming frame's first visible picture.
      var carried = applyCameraPose(staging, captureCameraPose(oldActive));
      staging.setAttribute("data-camera", carried ? "carried" : "default");

      // Atomic synchronous swap: visible 3D scene AND right-hand panel flip together in one JS tick,
      // while #banner-error stays bound to latestStatusEnvelope (never cleared by a delayed valid scene!).
      staging.setAttribute("data-snapshot-id", expectedSnapshotId);
      staging.setAttribute("data-revision", String(snap.revision));
      staging.classList.remove("staging");
      staging.classList.add("active");
      staging.removeAttribute("aria-hidden");

      oldActive.classList.remove("active");
      oldActive.classList.add("staging");
      oldActive.setAttribute("aria-hidden", "true");
      activeFrameSlot = activeFrameSlot === "a" ? "b" : "a";

      stagingSnapshot = null;
      abandonedFrames = 0;
      commitSnapshotPanel(snap);
      fitScene(false);

      if (queuedSnapshot !== null && queuedSnapshot.snapshot_id !== displayedSnapshotId) {
        pumpQueuedSnapshot();
      } else {
        queuedSnapshot = null;
        hideUpdating();
      }
    }

    // Every outcome other than a commit ends here, so no outcome keeps the single in-flight slot: never swap to this
    // frame; move on to the newer queued snapshot, or ask for the latest one again (after a growing pause while
    // frames keep failing). The visible frame and its panel stay as they are meanwhile.
    function abandonStaging() {
      if (myToken !== transitionToken) {
        return;
      }
      stopPendingPoll();
      stagingSnapshot = null;
      abandonedFrames += 1;
      if (queuedSnapshot !== null && queuedSnapshot.snapshot_id !== expectedSnapshotId) {
        pumpQueuedSnapshot();
      } else {
        queuedSnapshot = null;
        scheduleFreshRetry();
      }
    }

    // Runs only after the frame's load event, when its page and every script in it have loaded and run.
    function inspectStaging() {
      if (myToken !== transitionToken) {
        stopPendingPoll();
        return;
      }
      var win = null;
      var doc = null;
      try {
        win = staging.contentWindow;
        doc = staging.contentDocument;
      } catch (_e) {
        doc = null;
      }
      if (!win || !doc) {
        // A loaded frame whose document cannot be read is a browser error page: this scene never starts.
        abandonStaging();
        return;
      }
      try {
        // HTTP 409 JSON body returned for the page of an evicted /engine-view/<snapshot_id>/
        if (!doc.getElementById("stage") && doc.body && doc.body.textContent && doc.body.textContent.indexOf("SNAPSHOT_SUPERSEDED") !== -1) {
          abandonStaging();
          return;
        }
        // engine-boot.js (the first script of every engine page) records a script or style that failed to load and an
        // error raised while the engine started. Without its record this is not a working engine page at all.
        var boot = win.__osOpticsKitBoot;
        if (!boot || boot.failed) {
          abandonStaging();
          return;
        }
        // Engine viewer sets window.__opensciViewer ONLY after view.json finishes loading and viewer.init() renders!
        if (win.__opensciViewer) {
          var loadedDoc = win.__opensciViewer.doc;
          var loadedHash = loadedDoc && loadedDoc.identity && loadedDoc.identity.scene_content_hash;
          if (expectedSceneHash && loadedHash && loadedHash !== expectedSceneHash) {
            abandonStaging();
            return;
          }
          finishCommit();
          return;
        }
        // Engine viewer failed inside loadDocument() (e.g. view.json returned HTTP 409 SNAPSHOT_SUPERSEDED)
        var errNode = doc.getElementById("error");
        if (errNode) {
          var errText = errNode.textContent || "";
          if (errText.indexOf("409") !== -1 || errText.toLowerCase().indexOf("load") !== -1 || errText.indexOf("加载") !== -1) {
            abandonStaging();
            return;
          }
          // Non-superseded rendering error (e.g. WebGL unavailable): still commit panel coherently.
          finishCommit();
          return;
        }
        // Otherwise the engine started and its scene is still loading: keep waiting, however long a valid load takes.
      } catch (_e) {
        abandonStaging();
      }
    }

    staging.onload = function () {
      if (myToken !== transitionToken) {
        return;
      }
      inspectStaging();
      // Never abort a slow-but-valid scene load on an arbitrary timer; wait until __opensciViewer mounts or errors.
      if (myToken === transitionToken && stagingSnapshot !== null) {
        pendingPollTimer = window.setInterval(function () {
          if (myToken !== transitionToken) {
            stopPendingPoll();
            return;
          }
          inspectStaging();
        }, 35);
      }
    };

    staging.onerror = function () {
      abandonStaging();
    };

    staging.src = url;
  }

  function handleEnvelope(envelope) {
    if (!envelope || typeof envelope !== "object") {
      return;
    }
    var instance = (envelope.server && envelope.server.instance_id) || null;
    if (instance !== null && instance !== serverInstanceId) {
      if (retiredServerInstances[instance]) {
        // A late response from a viewer process this page has already left behind.
        return;
      }
      if (serverInstanceId !== null) {
        // The viewer was restarted on the same address: its states are numbered from 1 again and its snapshot ids
        // say nothing about the previous process's. Forget that ordering and any frame in flight, and stage the new
        // server's snapshot even where its id matches the one shown; the shown frame stays until the swap.
        retiredServerInstances[serverInstanceId] = true;
        latestSeenStateSeq = -1;
        stopPendingPoll();
        transitionToken++;
        stagingSnapshot = null;
        queuedSnapshot = null;
        displayedSnapshotId = null;
      }
      serverInstanceId = instance;
    }
    var seq = typeof envelope.state_seq === "number" ? envelope.state_seq : 0;
    // Strictly discard late / out-of-order responses superseded by a newer state_seq!
    if (seq < latestSeenStateSeq) {
      return;
    }
    latestSeenStateSeq = seq;
    latestStatusEnvelope = envelope;
    if (!displayedSnapshotId || envelope.status !== "ok" || !envelope.snapshot || !envelope.snapshot.is_computed_result) syncFigure();
    // Always reflect the newest input status immediately, independent of displayed/staging snapshot!
    renderBannerError(latestStatusEnvelope);

    var snap = envelope.snapshot || envelope.last_valid_snapshot;
    if (!snap) {
      stopPendingPoll();
      transitionToken++;
      stagingSnapshot = null;
      queuedSnapshot = null;
      hideUpdating();
      commitSnapshotPanel(null);
      return;
    }

    // Same snapshot already displayed: if nothing is staging, refresh metadata/banner immediately;
    // if an older snapshot is still staging, clear any stale queue and keep displayed coherent.
    if (snap.snapshot_id === displayedSnapshotId) {
      queuedSnapshot = null;
      if (stagingSnapshot === null) {
        hideUpdating();
        commitSnapshotPanel(snap);
      }
      return;
    }

    // Coalescing single-flight stager: never cancel a valid in-flight scene load!
    if (stagingSnapshot !== null) {
      if (snap.snapshot_id === stagingSnapshot.snapshot_id) {
        // Keep the newest copy of the snapshot metadata while staging continues.
        stagingSnapshot = snap;
        return;
      }
      // Coalesce newer snapshots into the single queue slot; it will start immediately when staging finishes.
      queuedSnapshot = snap;
      showUpdating(snap.revision);
      return;
    }

    // Idle: start staging this snapshot immediately.
    startStaging(snap);
  }

  function scheduleSnapshotRetry() {
    if (snapshotRetryTimer !== null) {
      return;
    }
    var delay = Math.min(RETRY_MAX_MS, RETRY_BASE_MS * Math.pow(2, Math.max(0, snapshotFailures - 1)));
    snapshotRetryTimer = window.setTimeout(function () {
      snapshotRetryTimer = null;
      fetchSnapshot();
    }, delay);
  }

  function fetchSnapshot() {
    var mySeq = ++snapshotRequestSeq;
    return fetch("/api/snapshot" + streamQuery, { cache: "no-store" })
      .then(function (r) {
        if (!r.ok) {
          throw new Error("HTTP " + r.status);
        }
        return r.json();
      })
      .then(function (envelope) {
        snapshotAnsweredSeq = Math.max(snapshotAnsweredSeq, mySeq);
        if (snapshotFailures > 0) {
          // The API answers again: drop the read error and the disconnected badge before applying the answer.
          snapshotFailures = 0;
          if (liveState === "disconnected") {
            liveState = typeof EventSource === "undefined" ? "polling" : (eventsOpen ? "live" : "reconnecting");
            renderLiveBadge();
          }
          renderBannerError(latestStatusEnvelope);
        }
        handleEnvelope(envelope);
      }, function (err) {
        if (mySeq < snapshotAnsweredSeq) {
          // A newer read already succeeded; this older failure says nothing about the API now.
          return;
        }
        // Nothing else may ask again (no further file change, hence no event), so keep asking on a growing pause
        // until the API answers; the verified frame and its panel stay as they are meanwhile.
        snapshotFailures += 1;
        liveState = "disconnected";
        renderLiveBadge();
        var box = el("banner-error");
        box.className = "banner banner-error";
        box.textContent = "Failed to load /api/snapshot: " + err;
        scheduleSnapshotRetry();
      });
  }

  function connectEvents() {
    if (typeof EventSource === "undefined") {
      liveState = "polling";
      renderLiveBadge();
      window.setInterval(fetchSnapshot, 1000);
      return;
    }
    var es = new EventSource("/api/events" + streamQuery);
    es.addEventListener("open", function () {
      eventsOpen = true;
      liveState = "live";
      renderLiveBadge();
    });
    es.addEventListener("state", function () {
      liveState = "live";
      renderLiveBadge();
      fetchSnapshot();
    });
    es.addEventListener("snapshot", function () {
      liveState = "live";
      renderLiveBadge();
      fetchSnapshot();
    });
    es.addEventListener("status", function () {
      liveState = "live";
      renderLiveBadge();
      fetchSnapshot();
    });
    es.addEventListener("error", function () {
      eventsOpen = false;
      liveState = "reconnecting";
      renderLiveBadge();
    });
  }

  function setLang(next) {
    if (next !== "en" && next !== "zh") {
      return;
    }
    if (window.OSOPrefs) {
      // stored for the next start (standalone only; a host workbench's language is never stored)
      window.OSOPrefs.locale.set(next === "zh" ? "zh-CN" : "en");
    }
    relabel(next);
  }

  function relabel(next) {
    if (next === lang) {
      return;
    }
    lang = next;
    applyStaticLabels();
    if (updatingRevision !== null) {
      showUpdating(updatingRevision);
    }
    syncIframeLang(getActiveFrame(), true);
    if (displayedSnapshotId && displayedSnapshot) {
      commitSnapshotPanel(displayedSnapshot);
    } else if (latestStatusEnvelope) {
      renderBannerError(latestStatusEnvelope);
    }
  }

  el("btn-lang-en").addEventListener("click", function () { setLang("en"); });
  el("btn-lang-zh").addEventListener("click", function () { setLang("zh"); });
  var themeSelect = document.getElementById("theme-select");
  if (themeSelect && window.OSOPrefs) {
    themeSelect.addEventListener("change", function () { window.OSOPrefs.theme.set(themeSelect.value); });
  }
  // the system language, another tab, or the host workbench changed the language: follow it in place
  if (window.OSOPrefs) {
    window.OSOPrefs.onChange(function (kind) {
      if (kind === "locale") {
        relabel(detectLang());
      } else if (kind === "theme") {
        if (themeSelect) {
          themeSelect.value = window.OSOPrefs.theme.pref();
        }
        // both frames: the one shown and the one staging (a page still loading reads the new theme itself)
        syncFrameTheme(getActiveFrame());
        syncFrameTheme(getStagingFrame());
      }
    });
  }

  // The audit page of a live broadcast: Esc goes back to the broadcast (outside full screen, where Esc leaves it).
  // Inside the Live page's Inspect overlay that is closing the overlay (a call into the Live page, same origin), with
  // a visible Back control at the start of the top bar; the Live page was never left, so nothing reloads.
  if (inspectHost) {
    (function () {
      var css = document.createElement("link");
      css.rel = "stylesheet";
      css.href = "/assets/live-inspect.css";
      document.head.appendChild(css);
      var back = document.createElement("button");
      back.type = "button";
      back.id = "btn-back-live";
      back.className = "oso-back-live";
      back.addEventListener("click", function () { inspectHost.close(); });
      var left = document.querySelector(".topbar-left");
      if (left) {
        left.insertBefore(back, left.firstChild);
      } else {
        document.body.insertBefore(back, document.body.firstChild);
      }
      inspectHost.attached(document);
      // Escape in the 3D view (the engine frames: documents of their own) closes the overlay too
      ["engine-frame-a", "engine-frame-b"].forEach(function (id) {
        var frame = document.getElementById(id);
        if (!frame || typeof inspectHost.escapeIn !== "function") {
          return;
        }
        frame.addEventListener("load", function () { inspectHost.escapeIn(frame.contentWindow); });
        inspectHost.escapeIn(frame.contentWindow);
      });
    })();
  }
  if (window.location.pathname === "/audit") {
    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && !document.fullscreenElement && !event.defaultPrevented) {
        if (inspectHost) {
          event.preventDefault();
          inspectHost.close();
        } else {
          window.location.assign("/");
        }
      }
    });
  }

  // The scene's height when the page is one column (a narrow window, or the Live page's Inspect overlay beside the
  // workbench's chat; viewer.css): the 3D view's frame fills what the window leaves beside the scene's own header and
  // footer (the top bar scrolls away above it, the inspector's cards follow below it), and is never so short that the
  // engine's 3D canvas inside it gets less than a 16:9 picture of its width (the engine's own controls above the canvas
  // wrap to more rows in a narrow frame). The canvas is measured in the engine's page (same origin) and the frame grown
  // or shrunk by what it lacks or has to spare, a few frames in a row until it holds; a two-column page keeps its
  // columns at the window's height. Every size is measured: never a share of the viewport.
  var sceneWrap = document.querySelector(".viewport-frame-wrap");
  var scenePane = sceneWrap ? sceneWrap.parentElement : null;
  var oneColumn = window.matchMedia ? window.matchMedia("(max-width: 960px)") : null;
  var SCENE_ASPECT = 9 / 16;
  var sceneFitRaf = 0;
  var sceneFitRounds = 0;
  function sceneCanvas() {
    try {
      var doc = getActiveFrame().contentDocument;
      var canvas = doc && doc.querySelector("canvas");
      var box = canvas ? canvas.getBoundingClientRect() : null;
      return box && box.width > 0 ? box : null;
    } catch (_e) {
      return null;
    }
  }
  function fitSceneNow() {
    sceneFitRaf = 0;
    if (!sceneWrap || !scenePane) {
      return;
    }
    if (!oneColumn || !oneColumn.matches) {
      if (sceneWrap.style.height) {
        sceneWrap.style.removeProperty("height");
      }
      return;
    }
    var current = sceneWrap.getBoundingClientRect().height;
    var chrome = scenePane.getBoundingClientRect().height - current;
    var target = Math.max(window.innerHeight - chrome, 0);
    var canvas = sceneCanvas();
    if (canvas) {
      var need = canvas.width * SCENE_ASPECT;
      if (canvas.height < need - 1) {
        target = Math.max(target, current + (need - canvas.height));
      } else if (current > target) {
        target = Math.max(target, current - (canvas.height - need));
      } else {
        target = Math.max(target, current);
      }
    }
    target = Math.round(target);
    if (Math.abs(target - current) > 1) {
      sceneWrap.style.height = target + "px";
      // the engine's page lays its canvas out again: measured once more on a later frame (a few rounds at most)
      if (sceneFitRounds++ < 8) {
        fitScene(true);
      }
    } else {
      sceneFitRounds = 0;
    }
  }
  function fitScene(again) {
    if (!again) {
      sceneFitRounds = 0;
    }
    if (!sceneFitRaf) {
      sceneFitRaf = window.requestAnimationFrame(fitSceneNow);
    }
  }
  if (sceneWrap) {
    window.addEventListener("resize", function () { fitScene(false); });
    if (oneColumn && oneColumn.addEventListener) {
      oneColumn.addEventListener("change", function () { fitScene(false); });
    }
    ["engine-frame-a", "engine-frame-b"].forEach(function (id) {
      var frame = document.getElementById(id);
      if (frame) {
        frame.addEventListener("load", function () { fitScene(false); });
      }
    });
    if (window.ResizeObserver && scenePane) {
      var sceneObserver = new ResizeObserver(function () { fitScene(false); });
      Array.prototype.forEach.call(scenePane.children, function (child) {
        if (child !== sceneWrap) {
          sceneObserver.observe(child);
        }
      });
    }
    fitScene(false);
  }

  applyStaticLabels();
  fetchSnapshot();
  connectEvents();
})();
