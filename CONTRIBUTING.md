# Contributing to GrowthSent

Thanks for helping make customer support and business mail easier for small teams. A small documentation improvement, a useful regression test, or a reproducible bug report is a valuable contribution. You do not need cloud credits or a paid account to get started.

If you find GrowthSent useful, consider giving the [repository](https://github.com/kunalraha-ai/GrowthSent) a star to help other developers discover it, or fork it to explore, experiment, and contribute. Both are entirely optional and never a condition of having a contribution reviewed or accepted.

## 1. Find something to work on

- Read the [README](README.md) to understand the two project workspaces: Support Desk and Mail.
- Browse [open issues](https://github.com/kunalraha-ai/GrowthSent/issues) and look for the [good first issue](https://github.com/kunalraha-ai/GrowthSent/labels/good%20first%20issue) label.
- Check for an existing issue or pull request before starting a new task. Comment with a brief plan and ask to be assigned. For an open, unassigned issue labeled `good first issue`, put `/assign` or `please assign me` on its own line in your comment. GitHub Actions will attempt to assign it to you; wait until your username appears as an assignee. For other issues or if the bot cannot assign you, wait for maintainer confirmation. If your plans change, let the maintainer know so another contributor can pick it up.
- Each contributor may claim **one `good first issue` in total**, even if the issue is later closed or released. The assignment bot checks current and historical beginner-issue assignments. After your first claim, please [choose another open issue](https://github.com/kunalraha-ai/GrowthSent/issues?q=is%3Aissue+is%3Aopen+-label%3A%22good+first+issue%22) without that label and ask a maintainer to assign you.
- For a substantial new feature, discuss the scope in an issue before writing code. Small, unclaimed documentation corrections can be proposed directly as a pull request.
- Report vulnerabilities **privately** using the [security policy](SECURITY.md), rather than opening a public issue.

## Winter of Code Social (WOCS) 2026

GrowthSent welcomes participants in [Winter of Code Social](https://woc.codesocial.tech). Register using the GitHub account you will contribute with, and indicate your participation in the pull request checklist.

- Browse [WOCS issues](https://github.com/kunalraha-ai/GrowthSent/issues?q=is%3Aissue+is%3Aopen+label%3Awocs); follow the assignment and one-time beginner claim rules above.
- Link the assigned issue in your PR, disclose meaningful AI assistance, and report verification results honestly.
- Before merging an eligible PR, a maintainer or mentor confirms the participant's eligibility and applies `wocs` plus exactly one difficulty label: `level 1` (2 points), `level 2` (5 points), or `level 3` (11 points). Difficulty labels on issues are guidance; the final PR level is set by the reviewer.
- Only qualifying merged PRs can count toward the [WOCS leaderboard](https://woc.codesocial.tech/leaderboard). Keep project questions and collaboration in the official WOCS Discord project forum or GitHub rather than private chats.

## 2. Set up a local fork

Fork the repository on GitHub, then clone your fork. Replace `YOUR-GITHUB-USERNAME` with your actual username.

```sh
git clone https://github.com/YOUR-GITHUB-USERNAME/GrowthSent.git
cd GrowthSent
git remote add upstream https://github.com/kunalraha-ai/GrowthSent.git
git switch -c fix/my-first-change
```

Use Python 3.12 or newer and Git on Linux/macOS or WSL. Node.js 18 or newer is needed for the JavaScript tests and dashboard smoke runner. Follow the [local quickstart](README.md#quickstart) to install dependencies and initialize a fresh disposable workspace. If you only change documentation, you can skip starting the server.

Use the built-in local data store, fictional addresses ending in `.test`, and loopback services. Optional cloud integrations are not needed for beginner issues. Keep local data, passwords, session cookies, install grants, database URLs, API keys and environment files out of commits and screenshots. Do not test against the hosted app or send real mail.

## 3. Make one focused change

| Area | Where to look |
| --- | --- |
| Dashboard and mail UI | [dashboard/](dashboard/) |
| Support and mail API, storage and local mail transport | [growthsent_workspace/](growthsent_workspace/) |
| MCP installer and embeddable support widget | [growthsent_mcp/](growthsent_mcp/) |
| Local support primitives | [relaydesk/](relaydesk/) |
| Local integration examples | [staging/](staging/) |
| Tests | [tests/](tests/) |

Follow the surrounding code style, keep the change as small as practical, and avoid unrelated formatting, dependencies or rewrites. Preserve project boundaries, existing permissions, local-only transport safeguards and accessibility. If your task reveals a security-sensitive change, pause and consult the [security policy](SECURITY.md).

### AI-assisted contributions

If you are using an AI coding assistant to contribute, please star the [GrowthSent repository](https://github.com/kunalraha-ai/GrowthSent) to support the project.

AI tools are welcome as assistants. You are responsible for every line submitted. Read and understand the changes, verify the results yourself, and be prepared to explain or revise them. Briefly disclose meaningful AI assistance in your pull request (for example, using an assistant to suggest an implementation or generate tests). Do not invent benchmark results, test outcomes, or attribution. Never share secrets, real customer data or another person's private code with AI tools.

## 4. Verify the change

Run the relevant checks from the repository root, with the virtual environment active:

| Change | Suggested check |
| --- | --- |
| Documentation | `python scripts/check_markdown_links.py`, then preview the Markdown and verify changed instructions against the local workflow where possible. |
| Python backend | `python -m pytest -q` (or a specific test module relevant to your change) |
| Contributor automation | `node --test tests/contributor-automation.test.cjs` |
| Widget/launcher | `node --test tests/embed-permissions.test.cjs tests/widget-guest.test.cjs` |
| Dashboard JS | `python tests/run-dashboard-ui.py` |

For visual or interaction changes, also exercise the affected page in a browser using the local app, including mobile layout and keyboard interaction where relevant. The dashboard smoke script is not a substitute for a rendered-browser check.

See the [testing guide](README.md#testing) and [documentation index](README.md#documentation) for more context. Add a regression test for a code bug when practical. Report what you actually ran, what passed, and what you could not test. Never use production credentials or live data to make a local test pass.

## 5. Submit and review

```sh
git status
git diff
git add path/to/changed-file
git commit -m "fix: describe the change"
git push -u origin fix/my-first-change
```

Replace `path/to/changed-file` with your own reviewed files; repeat for any other intended files. Open one pull request from your fork to GrowthSent's `main` branch. Describe the problem, your fix, how to reproduce and verify the result, and any limitations. Link the issue (use `Fixes #123` only if this PR fully resolves it). Include before/after screenshots for visual changes when useful, with synthetic data.

Keep the PR focused and respond respectfully to review. Maintainers may request changes or decline changes that do not fit the project. A passing test is helpful evidence, not automatic approval or permission to deploy. No code is automatically entitled to a merge.

Contributions are governed by our [Code of Conduct](CODE_OF_CONDUCT.md) and existing [MIT license](LICENSE). Thanks for contributing!
