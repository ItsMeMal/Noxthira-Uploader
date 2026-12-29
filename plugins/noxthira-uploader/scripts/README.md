# OAuth setup helper

Run this one-time helper on your own computer, not in the Claude Code cloud session:

~~~bash
node scripts/google-oauth-setup.mjs /path/to/client_secret.json
~~~

Use a Google OAuth Client ID whose application type is **Desktop app**. The helper uses the local loopback redirect and PKCE, then prints the three values needed by the plugin. Do not share the output publicly or commit it.
