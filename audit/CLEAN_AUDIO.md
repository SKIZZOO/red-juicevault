# Cleaner web audio and heart-only favorites

The reported symptom was popping/static in Chrome or Edge, including Flat EQ. This change addresses avoidable processing discontinuities in the application; reproducing a synthetic fixture is not proof that the user's particular device noise is eliminated.

- Flat, nightcore and slowed playback take a direct gain/analyser path without the bass filters, feedback delay or effects limiter. Deliberate speed effects retain the existing pitch-preservation behavior.
- Normal-speed clock corrections use resampling instead of repeatedly invoking pitch time-stretching. Corrections are bounded to 0.5%, with a separate release threshold to reduce speed toggling near the sync boundary. New playback sessions begin at nominal speed; hidden tabs return to nominal speed.
- EQ updates are idempotent. Repeated state/sync updates no longer reset gains to zero or restart 8D panning. Actual parameter changes use short AudioParam ramps; panning follows audio time instead of animation-frame counts.
- Boosted/delayed effects have reserved headroom and their own limiter. Dry/wet gains crossfade effect changes. Volume is applied through one ramped gain stage rather than an immediate media-volume jump plus another gain.
- The Discord favorite button now contains only the heart emoji, retaining its persistent ID, private acknowledgement and clicker's account identity.

Validation: all 55 Python regressions pass, including the heart-only panel control. Instrumented Web Audio checks cover direct Flat routing, unchanged-EQ no-ops, continuous panning, ramps, effect headroom and single-stage volume. A real Chromium media-element/AudioWorklet fixture measures a continuous 440Hz signal while clock corrections run, with no step exceeding the fixture's continuity threshold. Existing clock, skip, replay, seek and resync checks pass. Live listening on the affected browser/device is the remaining confirmation after installing and reloading the cog.
