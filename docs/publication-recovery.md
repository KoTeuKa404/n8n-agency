# Publication recovery

Use /publication_issues to list uncertain or in-progress posts.
For publish_unknown, verify the target channel manually, then use
/resolve_publication ID delivered confirm or
/resolve_publication ID not_delivered confirm.
The latter returns the post to approved without sending anything.

A crash can leave a post in publishing. Stop all bot instances and back up
the database before recovery. With a trusted SQLite client, change only the
affected post to publish_unknown using a parameterized UPDATE with both
its ID and current status publishing as conditions. Restart the bot and
follow the manual verification procedure above. Never automatically retry
an uncertain delivery. Telegram does not offer an exactly-once guarantee.
