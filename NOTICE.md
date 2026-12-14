# Third-party notices

## Speech recognition model
The default transcription engine uses **NVIDIA Parakeet TDT 0.6B v3**
(<https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3>), licensed under
**CC-BY-4.0**. © NVIDIA Corporation. The model is downloaded on first use and is
not redistributed in this repository. It is run through
[onnx-asr](https://github.com/istupakov/onnx-asr) (MIT).

The optional Whisper engine uses OpenAI Whisper weights (MIT) through
[faster-whisper](https://github.com/SYSTRAN/faster-whisper) (MIT).

## Discord voice
Voice receive uses [discord.js](https://discord.js.org) and
[@discordjs/voice](https://github.com/discordjs/discord.js) (Apache-2.0), with
DAVE end-to-end encryption through
[@snazzah/davey](https://github.com/Snazzah/davey) (MIT).
