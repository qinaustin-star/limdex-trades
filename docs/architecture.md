# Architecture

`finders/` generates upgrade/downgrade proposals. `gate/` handles owned-copy
exclusions. `executor/` prepares candidates and runs the sending workflow.
`core/` contains shared APIs, pricing, recipes, naming, saved state and
workspace recovery. `webui/` supplies the Flask routes and desktop interface.

A proposal recipe is separate from display pricing: changing a valuation
source must not silently mutate item IDs, quantities or actual Robux.
Preparation and sending are distinct actions. Restoring a workspace never
resumes a sender, and recovered trades must be prepared again.

The localhost UI uses fixed port 5000. Native desktop dependencies are kept
in the folder package rather than unpacked on every launch.

`extension/` is an optional credential-sync browser extension and native host.
[Limdex Catalog](https://github.com/qinaustin-star/rolimons-extension)
filters the catalog and stages item exports into Limdex Market separately.
