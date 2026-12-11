# Bridge 0.12 on 18.0: notes

18.0 is the reference line of 0.12 (`claude/bridge-0-12-port-18-0-fb740f`): the contract
([TOKEN_READ_MODES_0_12.md](TOKEN_READ_MODES_0_12.md), [DISCUSS_CONTRACT.md §12](DISCUSS_CONTRACT.md),
[CAPABILITIES_0_12.md](CAPABILITIES_0_12.md)) was built here first, so nothing was ported to this branch.
16.0, 17.0, 19.0 and 20.0 keep their own `docs/PORT_NOTES_0_12.md` with what their port changed.

## Release gate on the newest image (S10, 2026-12-11)

`python tools/release_gate/release_gate.py 18 --image odoo:18.0@sha256:580af0e1c1d7bd791bb085400faaf1d56be091ea91a8d0706fb73b5fa876c174` (build 18.0.20261203, image of 2026-12-03, the newest
`odoo:18.0` on 2026-12-11): **GATE PASSED, 15 checks, 0 failed**. Every test run (a to d) 388 tests, 0 failed, 0
errors; (e) 76 default tests; (f) no ERROR / WARNING line from this module. Upgrades to `18.0.0.12.0`, each
followed by the default tests (76 run, 0 failed): store (origin/18.0, 18.0.0.11.10), 0.11.2, `origin/release/0.11.1-18.0` (18.0.0.11.1), 18.0.0.11.10 (what clients run today; the same commit as the store, e844858).
Nothing broke on this image: no code change.
