---
title: Speaking to the Tutor
---

# Speaking to the Tutor

A child can press the microphone in the chat and speak instead of typing. It is off for every child
until a parent or the school allows it.

## Allowing it

**At home.** In the parent dashboard, open **Children** and choose **Allow Speaking**. For a child under
13 an email with a form comes to the parent's address. Speaking is on once the form is signed. For a new
child, the form for the profile has a box for it too. From 13 on, the button is enough.

**At a school.** On the **Students** page of the admin page, check the students and choose **Speaking**. The
school can decide this for the students it consented for. If a parent consented to the profile, the parent
decides about speaking too.

The child then loads the chat page again and sees the microphone. **Turn Off Speaking** works at once.

The first time, the computer that runs snflwr.ai downloads a program for it, about 650 MB. That takes a
few minutes, and the dashboard says when it is not ready or didn't work.

## What happens to the recording

- It goes to the computer that runs snflwr.ai, is turned into text there and is deleted at once. It is held
  in memory only, never in a file, and sent to nobody else.
- Nothing looks at whose voice it is, and no voice print is made.
- The child reads the text in the message box, can correct it, and sends it. In the chat page's own audio
  settings a child can choose to have it sent at once. After that it is a message like any other, with the
  same safety checks, alerts and [deletion dates](DATA_RETENTION.md).
- When the program was mostly guessing, the child is asked to say it again or to type.

Voice calls with the tutor stay off.

**It mishears.** More often with young children, with an accent, and in a noisy room. So a safety check can
miss something that a child said: [what we measured](../safety/SAFETY_LIMITATIONS.md#12-a-spoken-message-can-be-misheard).

## Reading answers aloud

This needs no permission, because it takes in nothing from the child. The button below an answer uses a
voice of the device, never one that sends the text to the browser's maker. A browser without a voice of
its own says so. With the voice server of the [Tier 1 apps](../../docker/compose/README.md), that server
reads, and keeps no copy.

An answer with help lines, such as 988, is read aloud only when somebody presses the button, also when the
chat page is set to read every answer aloud. Others in the room could hear it.

## What it needs

- **English.** The program understands no other language.
- **A secure address.** Browsers allow the microphone only at an address with `https`, or on the computer
  itself (`localhost`). Homes set up with `./deploy.sh` have one for
  [other devices](HOME_NETWORK_ACCESS.md). The install on one computer (`start_snflwr`) can use the
  microphone on that computer only.
- **Memory.** Up to 1 GB more for the chat page while somebody speaks, and 2 GB for a recording of two
  minutes, which is the longest. It is given back when nobody has spoken for 15 minutes. It runs on the
  processor, not on the graphics card. Five seconds of speech take under half a second.

One recording is read at a time. In a class, the others wait a moment. When 24 are waiting, the next child
is asked to type.

## A computer without internet

Download these four files on another computer, from
[this version](https://huggingface.co/istupakov/parakeet-tdt-0.6b-v2-onnx/tree/13288b36e8b7a7e90d46f10cae60d9c5ec7b1d45)
of the program, into one folder named `parakeet-tdt-0.6b-v2`:

`nemo128.onnx`, `encoder-model.int8.onnx`, `decoder_joint-model.int8.onnx`, `vocab.txt`

Then copy the folder into the chat page and start it again:

```bash
chat=snflwr-frontend   # with the install on one computer (start_snflwr): chat=open-webui
docker exec $chat mkdir -p /app/backend/data/cache/snflwr-voice
docker cp parakeet-tdt-0.6b-v2 $chat:/app/backend/data/cache/snflwr-voice/
docker restart $chat
```

**Kubernetes** always needs this, because the network rules keep the chat page off the internet:

```bash
chat=$(kubectl -n snflwr-ai get pod -l app=open-webui -o name | cut -d/ -f2)
kubectl -n snflwr-ai exec "$chat" -c open-webui -- mkdir -p /app/backend/data/cache/snflwr-voice
kubectl -n snflwr-ai cp parakeet-tdt-0.6b-v2 "$chat":/app/backend/data/cache/snflwr-voice/ -c open-webui
kubectl -n snflwr-ai rollout restart deployment/open-webui
```

At the start the files are compared with their checksums. A file that differs is removed.

## The program

[Parakeet TDT 0.6B v2](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v2) by NVIDIA, licensed under
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), converted to ONNX and made smaller by
[Ilya Stupakov](https://huggingface.co/istupakov/parakeet-tdt-0.6b-v2-onnx). snflwr.ai uses these files
unchanged and doesn't ship them.

We chose it after comparing four programs on 100 recordings of children up to 11 whose first language is
Chinese ([speechocean762](https://www.openslr.org/101/)). It got 31 of 100 words wrong, and 40 with children up to 8. The one that Open WebUI brings got 41 and 58
wrong. Children who grew up with English should be understood better, but we haven't measured it.

The code is `docker/open-webui/voice_input.py` (hearing) and `core/voice_input.py` (who may).
