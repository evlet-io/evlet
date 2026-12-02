# Next steps

You have a site running a Notes app.

## Another site, same app

```sh
evlet instance beta
evlet install notes --instance beta
evlet serve beta --port 8002
```

Beta has its own administrator, database and files. It shares the Notes source
with Acme. Stop every affected site before changing shared app source for an
upgrade, then migrate each site. See [Upgrade or retire an app](../guides/upgrade-an-app.md).

## Where to go from here

- [Projects, apps and instances](../concepts/projects-apps-instances.md) and
  [models](../concepts/models.md) explain the parts you just used.
- [What you can customize](../guides/customize-an-app.md) walks through models, lists,
  actions, permissions and migrations in the Notes starter.
- [The app layout](../reference/app-layout.md) lists the folders of an app and what Evlet
  finds in them.
- [CLI](../reference/cli.md) describes every command.
- [Serve a site on a domain](../operations/deploy.md) puts a site behind Caddy on a server.

The [documentation map](../index.md) lists every page.
