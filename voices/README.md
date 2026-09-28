# Voices

The Qwen3-TTS Base model has no preset voices; it clones one from a reference recording. Each voice is a pair of files here:

- `<name>.wav`: 5–15 seconds of one person speaking clearly in Hindi or Hinglish, mono, no background noise or music.
- `<name>.txt`: the exact words spoken in the recording.

Set `QWEN_VOICE=<name>` in `.env`. Record only a voice you have permission to use, and never copy one from another project. Recordings stay out of version control; only this file is tracked.
