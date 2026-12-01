# Your first site

These steps create a Notes app and a site called Acme. The command-line tool calls a
site an **instance**. [Install Evlet](install.md) first.

## In a hurry: one command

```sh
evlet setup myproject --app notes --instance acme --dev
```

This runs the steps below in one go, and starts the site as in
[Change and test your app](first-app.md): it creates the project, the Notes app and
the acme site, asks whether you trust the app, installs it and starts `evlet dev`
on 127.0.0.1 with a one-time sign-in link. If a step fails, the message names it.
Fix the cause and run the same command again; finished steps are skipped. Without
`--dev` it stops after installing and prints the command that starts the site.
Read on to see what each step does.

## Create a project and app

```sh
evlet setup myproject
cd myproject
evlet app notes
```

The project has two folders: `apps/` for reusable app code and `instances/` for
sites. The new app is one Python package in `apps/notes/`. Its first model,
`apps/notes/models/item.py`, is an Item with a required title and the roles that
may use it. Creating the app does not create a database or run app code.
[The app layout](../reference/app-layout.md) describes each folder.

## Create your site

```sh
evlet instance acme
evlet install notes --instance acme
```

Installation asks whether you trust the app. Python app code runs on your
computer, so review downloaded apps before accepting. For scripts, use `--trust`
after that review. Installation creates the site's database, creates the app's
tables straight from its models, and records the app version and contents in
`instances/acme/apps.lock`. That is the rule for every app new to an instance,
including a second app installed later: its first models need no migration.
From then on, every model change needs one ([Change and test your app](first-app.md)).

## Open it

Every instance has a built-in Administrator (username `admin`) with no password, and
there is no default password. Set one (at least 15 characters by default), then serve:

```sh
evlet users set-password acme admin
evlet serve acme
```

If you skip the first command, `evlet serve` reminds you at startup:
`The built-in Administrator has no password yet. Set one with: evlet users set-password acme admin`.
(Under `evlet dev` you need neither: it prints a one-time sign-in link that opens
"Set your password".)

Open **http://127.0.0.1:8000** and sign in as `admin`. You land on the first list,
**Items**; create a record there. Docs stays reachable from the navigation.

Press Control-C to stop the server. Run the same command to return to your site;
records, accounts and private files remain in `instances/acme/`.

Next: [change and test your app](first-app.md).
