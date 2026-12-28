# Security

## Reporting a hole

Please report it privately, not as an issue:
**[Report a vulnerability](https://github.com/gemane/pamten-backend/security/advisories/new)**. Only the
maintainer reads what you write there. All you need is a GitHub account.

It helps to have:

- what somebody could do with it,
- the steps that show it, as few as possible,
- the commit you looked at.

A hole in the page itself belongs to
[the frontend's form](https://github.com/gemane/pamten-frontend/security/advisories/new). If you are not sure
which of the two it is, take the one above.

## Where to try it out

On your own computer. The [README](README.md#getting-started) starts the whole app there, with invented
companies and an account for each role.

Please leave the dev site, its API and its database alone: no scans, no load, no attempts on an account
that is not yours. They are small machines, and the accounts on them belong to people.

## What happens then

One person looks after this project, so an answer can take some days. You get it in the report itself. A
correction goes into `develop` and is on the dev site within minutes. Once it is there, the report can be
made public, with your name if you like. There is no reward in money.

Only the newest state of `develop` is corrected. There is no release yet, so there is no older version
to look after.

## What belongs elsewhere

- **A known weakness in a library.** The CI job `Dependency audit` finds those, and Dependabot proposes the
  update ([how](docs/development.md#security-updates)). Report it only if you can show how this app is
  open to attack through it.
- **A wrong line in the graph.** Use "Report" in the app, or open an issue
  ([more](CONTRIBUTING.md#what-is-welcome)).
- **Data about yourself.** The [privacy page](https://dev.owlgraph.org/legal/privacy.html) says whom to
  write to.
