- **Fast Path:** a change to existing behaviour that touches at most three
  files in `Source`, none in `Infra`, adds no dependency, changes no screen
  and no user-facing text, and leaves no decision to the user. It skips
  Discovery, Copy, UI/UX and Architecture, and with them the spec, the ADR
  and the design gate. Coding, Testing and Security run, and the second
  review where the project turns it on.
