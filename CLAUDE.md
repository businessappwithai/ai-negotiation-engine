# gstack

This project has [gstack](https://github.com/garrytan/gstack) installed under
`~/.claude/skills/gstack`.

- Use the `/browse` skill from gstack for all web browsing. Do not use
  `mcp__claude-in-chrome__*` tools.
- **Known limitation in this sandbox:** `/browse`'s underlying binary failed
  to build here because its bundled Playwright requires Chromium build 1208
  from `cdn.playwright.dev`, which this environment's network proxy blocks
  (the sandbox ships a different Chromium revision that isn't a drop-in
  replacement). Re-run `~/.claude/skills/gstack/setup` in an environment with
  access to that host to finish the browser build before relying on
  `/browse`.

Available gstack skills:

`/office-hours`, `/plan-ceo-review`, `/plan-eng-review`, `/plan-design-review`,
`/design-consultation`, `/design-shotgun`, `/design-html`, `/review`, `/ship`,
`/land-and-deploy`, `/canary`, `/benchmark`, `/browse`, `/connect-chrome`,
`/qa`, `/qa-only`, `/design-review`, `/setup-browser-cookies`,
`/setup-deploy`, `/setup-gbrain`, `/retro`, `/investigate`,
`/document-release`, `/document-generate`, `/codex`, `/cso`, `/autoplan`,
`/plan-devex-review`, `/devex-review`, `/careful`, `/freeze`, `/guard`,
`/unfreeze`, `/gstack-upgrade`, `/learn`
