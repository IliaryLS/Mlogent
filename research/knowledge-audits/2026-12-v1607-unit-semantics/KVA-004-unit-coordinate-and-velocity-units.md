# KVA-004 — Unit coordinates and movement-rate units

## Proposition and source

Knowledge claims reviewed:

- knowledge/06-mlog/M07-单位与逻辑控制.md:56–57, 73, 76 says ucontrol move / within coordinates and radii are tile coordinates.
- knowledge/04-units/U01-movement.md:20–32 says UnitType.speed is world units per tick and converts it to tiles per second.
- knowledge/06-mlog/M04-读写与感知.md:53–58 lists unit x, y, velocityX/Y, and speed as readable attributes, but does not state their units.

Target: Mindustry v160.7 source commit 17012d61d9e4c3cbd9820d87e81c24495486ac53 and the matching official v160.7 server runtime.

| Subclaim | Status | Evidence type |
|---|---|---|
| ucontrol x/y/radius are tile-scale values converted to world coordinates by multiplying by 8 | VERIFIED under the tested v160.7 conditions | SOURCE + RUNTIME |
| Unit sensor x/y return continuous world position divided by 8, not integer tile indices | SOURCE_SUPPORTED; the runtime fixture returned fractional values | SOURCE + RUNTIME |
| Unit velocityX/Y are tiles per second | SOURCE_SUPPORTED; live values were read in runtime | SOURCE + RUNTIME |
| Unit @speed is the same as instantaneous velocity magnitude | REFUTED | SOURCE + RUNTIME |
| These units and formulas are identical in v159.3 | UNVERIFIED in this selected pass | No v159.3 source/runtime comparison |

## Source call chain

- core/src/mindustry/logic/LExecutor.java:352–380 converts p1, p2, and p3 with World.unconv before setting move target, approach radius, or evaluating within.
- core/src/mindustry/core/World.java:164–172 multiplies a logical coordinate by tilesize 8 in World.unconv and divides by 8 in World.conv.
- core/src/mindustry/entities/comp/UnitComp.java:276–277 returns x/y via World.conv.
- core/src/mindustry/entities/comp/UnitComp.java:278–279 returns velocityX/Y as vel.x/vel.y times 60 divided by tilesize, therefore tiles per second at the normal 60-tick scale.
- core/src/mindustry/entities/comp/UnitComp.java:298 returns speed as UnitType.speed times 60 divided by tilesize times speedMultiplier. core/src/mindustry/type/UnitType.java:55–56 documents UnitType.speed as world units per tick.

The unit speed scalar and the instantaneous x/y velocity components are separate measurements. Acceleration, drag, turning, terrain, boost/status multipliers, and reaching a target can make the current velocity lower than the speed attribute.

## Runtime experiment

Probe: probes/unit-coordinate-units.mlog. The official v160.7 LExecutor was run through Mlogsim with one flare, a core so the team unit cap was nonzero, 370 ticks, and world updates enabled. Mlogsim selected a clean spawn point near --unit-pos 6,4; the actual first sensed position was x=5.5, y=3.5, so the requested anchor is not treated as the exact spawn coordinate.

Observed result in results/unit-coordinate-units-v160.7.json:

- Initial sensed x/y: 5.5 / 3.5.
- Move target: 10 / 4.
- Final sensed x/y: 10.119263 / 4.085365.
- ucontrol within 10 4 1 returned 1.
- @speed stayed 20.25.
- The largest sampled positive velocityX during this approach was 13.678251; the final velocityX/Y were about -0.1088 / -0.0756 while the unit corrected near its target.

This is one short movement in a headless engine fixture, not a general maximum-speed benchmark. It is enough to show that @speed is not the instantaneous velocity vector and that the position and control values use the same tile-scale coordinate system.

## Correct reusable rule

Use tile-scale coordinates for ucontrol move, approach, target, within, and related unit coordinate slots. Read sensor @x/@y in that same scale; do not multiply those values by 8 before feeding them back to ucontrol. Read @velocityX/Y in tiles per second. Interpret @speed as the type/status speed scalar computed by the engine, not as the current velocity magnitude.

Conversion for a unit without other speed modifiers:

~~~text
tile/s = UnitType.speed(world-units/tick) × 60(ticks/s) ÷ 8(world-units/tile)
~~~

## Mlogent impact and follow-up

Add explicit unit columns for position, control coordinates/radius, velocity components, and speed. Keep world coordinates, logic tile-scale coordinates, and per-second rates distinct. Add a regression using a moving unit that senses x/y, reuses those values in within, and separately reads @velocityX/Y and @speed.

Unverified: rotation units, target-aim angle conventions, boost/status changes, terrain effects, non-60 tick-rate behavior, and cross-version changes. No client rendering or multiplayer result is claimed.
