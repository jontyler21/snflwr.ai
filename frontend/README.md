# The chat page

Children chat in [Open WebUI](https://github.com/open-webui/open-webui). snflwr.ai uses
its published image and doesn't keep a copy of its source here.

```
Browser -> Open WebUI -> snflwr-api (consent, limits, safety checks) -> Ollama
```

**Open WebUI must only ever talk to snflwr-api.** `OLLAMA_BASE_URL` of the chat page is
the address of snflwr-api, never that of Ollama. A chat page that is connected to Ollama
works, but its chats skip the safety checks and the parental consent, and no parent sees
them.

`open-webui/docker-compose.yaml` is for the simple start scripts (`start_snflwr.sh`,
`start_snflwr.ps1` and `START_SNFLWR.bat`). `deploy.sh` and the school version have their
own files in `docker/compose/`, and Kubernetes has them in `enterprise/k8s/`.

What children may do there is set by the `USER_PERMISSIONS_` and `ENABLE_` lines in these
files. What a file turns off is turned off again at each start, also when somebody switched
it on in the admin settings of the chat page. Which models they see is decided by snflwr-api.

Open WebUI's license: [open-webui/LICENSE](open-webui/LICENSE).
