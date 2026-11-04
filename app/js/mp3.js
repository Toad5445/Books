// Audio helpers for voice-overs: read a WAV file and encode MP3 (with lamejs).

const LAME = 'https://cdn.jsdelivr.net/npm/@breezystack/lamejs@1.2.7/+esm';

/** A 16-bit PCM WAV file (as the PC sends it) -> { audio: Float32Array, sr }. */
export function decodeWav(buffer) {
  const v = new DataView(buffer);
  let sr = 24000;
  let pos = 12;
  while (pos + 8 <= v.byteLength) {
    const id = String.fromCharCode(v.getUint8(pos), v.getUint8(pos + 1), v.getUint8(pos + 2), v.getUint8(pos + 3));
    const size = v.getUint32(pos + 4, true);
    if (id === 'fmt ') sr = v.getUint32(pos + 12, true);
    if (id === 'data') {
      const n = Math.floor(Math.min(size, v.byteLength - pos - 8) / 2);
      const audio = new Float32Array(n);
      for (let i = 0; i < n; i++) audio[i] = v.getInt16(pos + 8 + i * 2, true) / 32768;
      return { audio, sr };
    }
    pos += 8 + size + (size % 2);
  }
  throw new Error('That audio couldn’t be read.');
}

export async function encodeMp3(audio, sr, kbps = 96) {
  const lame = await import(LAME);
  const encoder = new lame.Mp3Encoder(1, sr, kbps);
  const pcm = new Int16Array(audio.length);
  for (let i = 0; i < audio.length; i++) pcm[i] = Math.max(-32768, Math.min(32767, Math.round(audio[i] * 32767)));
  const parts = [];
  for (let i = 0; i < pcm.length; i += 1152) {
    const chunk = encoder.encodeBuffer(pcm.subarray(i, i + 1152));
    if (chunk.length) parts.push(new Uint8Array(chunk));
  }
  const end = encoder.flush();
  if (end.length) parts.push(new Uint8Array(end));
  return new Blob(parts, { type: 'audio/mpeg' });
}

/** Simple WAV for in-page playback of phone-made audio. */
export function encodeWav(audio, sr) {
  const buf = new ArrayBuffer(44 + audio.length * 2);
  const v = new DataView(buf);
  const str = (o, s) => [...s].forEach((c, i) => v.setUint8(o + i, c.charCodeAt(0)));
  str(0, 'RIFF'); v.setUint32(4, 36 + audio.length * 2, true); str(8, 'WAVE');
  str(12, 'fmt '); v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true);
  v.setUint32(24, sr, true); v.setUint32(28, sr * 2, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true);
  str(36, 'data'); v.setUint32(40, audio.length * 2, true);
  for (let i = 0; i < audio.length; i++) v.setInt16(44 + i * 2, Math.max(-32768, Math.min(32767, Math.round(audio[i] * 32767))), true);
  return new Blob([buf], { type: 'audio/wav' });
}
