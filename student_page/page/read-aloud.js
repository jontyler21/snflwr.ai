// Reads answers aloud with a voice of the device.
//
// Many browsers also offer voices that send the text to their maker. Those are never used,
// so what a student and the tutor write stays here. A device without a voice of its own
// has no button for it.

const speaker = 'speechSynthesis' in window ? window.speechSynthesis : null;

function voice() {
  if (!speaker) return null;
  const own = speaker.getVoices().filter((v) => v.localService && /^en\b/i.test(v.lang));
  return own.find((v) => v.lang.replace('_', '-') === 'en-US') || own[0] || null;
}

/**
 * Calls back now and whenever the voices change, which browsers load late.
 * @param {(canRead: boolean) => void} tell
 */
export function whenAvailable(tell) {
  tell(voice() !== null);
  if (speaker) speaker.addEventListener('voiceschanged', () => tell(voice() !== null));
}

export function canRead() {
  return voice() !== null;
}

/** @param {string} text @param {() => void} atTheEnd */
export function read(text, atTheEnd) {
  const chosen = voice();
  if (!speaker || !chosen) {
    atTheEnd();
    return;
  }
  speaker.cancel();
  // Some browsers stop in the middle of a long text, so it is read sentence by sentence.
  const sentences = text.match(/[^.!?]+(?:[.!?]+|$)/g) || [text];
  sentences.forEach((sentence, at) => {
    const part = new SpeechSynthesisUtterance(sentence.trim());
    part.voice = chosen;
    part.lang = chosen.lang;
    part.rate = 0.95;
    if (at === sentences.length - 1) part.addEventListener('end', atTheEnd);
    part.addEventListener('error', atTheEnd);
    speaker.speak(part);
  });
}

export function stopReading() {
  if (speaker) speaker.cancel();
}
