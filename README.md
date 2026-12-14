# Sobudd Cogs

Custom cogs for [Red Discord Bot](https://docs.discord.red/).

## Installation
Add this repository to your Red instance, then install the cog you want:

```text
[p]repo add cogs https://github.com/Sobudd/cogs
[p]cog install cogs gnomeai
```

For the Whens cog, use `[p]cog install cogs Whens`.

## Gnomie configuration

Gnomie uses Ollama's chat API. By default, it connects to
`http://localhost:11434/api/chat`. If Ollama runs elsewhere, set its full API
URL with the bot-owner-only command:

```text
[p]gnomie seturl http://your-ollama-host:11434/api/chat
```

Then enable Gnomie in the server with `[p]gnomie enable`.