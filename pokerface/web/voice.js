// Voice for Poker Face: push-to-talk through the browser's speech recognition, and replies spoken by a voice
// installed on this computer. Both are optional: where either is missing, the game is the same typed game.
// Loaded before app.js, which reads the global Voice.
"use strict";

const Voice = (() => {
  const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  const synth = "speechSynthesis" in window ? window.speechSynthesis : null;

  // ---------- speaking: local voices only, so no reply text leaves this computer to be read aloud ----------
  let voices = [];
  const loadVoices = () => {
    voices = synth.getVoices().filter((v) => v.localService && /^en/i.test(v.lang));
  };
  if (synth) {
    loadVoices();
    synth.addEventListener("voiceschanged", loadVoices);
  }

  function pick(names = []) {
    for (const name of names) {
      const found = voices.find((v) => v.name.toLowerCase().includes(name.toLowerCase()));
      if (found) return found;
    }
    return voices[0] || null;
  }

  let finish = null; // resolves the line being spoken now

  function hush() {
    if (synth) synth.cancel();
    if (finish) finish();
  }

  // Speak a line sentence by sentence (long utterances get cut off in Chrome). Returns a promise that resolves
  // when the line is done or hushed, or null when there's no local voice to speak it with.
  function speak(text, names, onWord) {
    const voice = synth && pick(names);
    if (!voice) return null;
    hush();
    const sentences = text.split(/(?<=[.!?…])\s+/).filter(Boolean);
    return new Promise((resolve) => {
      // ponytail: a fixed watchdog, because some engines never fire "end"; it also caps a stuck line.
      const watchdog = setTimeout(done, 4000 + text.split(/\s+/).length * 700);
      function done() {
        clearTimeout(watchdog);
        if (finish === done) finish = null;
        resolve();
      }
      finish = done;
      sentences.forEach((sentence, i) => {
        const line = new SpeechSynthesisUtterance(sentence);
        line.voice = voice;
        line.lang = voice.lang;
        line.onboundary = (e) => { if (e.name === "word") onWord(); };
        line.onerror = done;
        if (i === sentences.length - 1) line.onend = done;
        synth.speak(line);
      });
    });
  }

  // ---------- listening: push-to-talk ----------
  const FAILED = {
    "not-allowed": ["The mic is blocked, so this call is typed.", true],
    "service-not-allowed": ["Voice typing isn't allowed in this browser, so this call is typed.", true],
    "audio-capture": ["No microphone found, so this call is typed.", true],
    "language-not-supported": ["Voice typing doesn't support English here, so this call is typed.", true],
    "network": ["Voice typing couldn't reach the speech service. Type it instead.", false],
    "no-speech": ["Didn't catch that.", false],
  };
  let recognition = null; // set from start() until "end", so start() is never called twice

  // Listen until stop(). Calls onWords with everything heard so far; the promise resolves with the final text,
  // or rejects with { message, blocked } where blocked means voice won't work for the rest of the call.
  function listen(onWords) {
    if (!Recognition || recognition) return null;
    const rec = new Recognition();
    rec.lang = "en-US";
    rec.continuous = true;
    rec.interimResults = true;
    recognition = rec;
    let heard = "";
    let failure = null;
    return new Promise((resolve, reject) => {
      rec.onresult = (e) => {
        heard = Array.from(e.results, (r) => r[0].transcript.trim()).join(" ").trim();
        onWords(heard);
      };
      rec.onerror = (e) => {
        if (e.error === "aborted") return;
        const [message, blocked] = FAILED[e.error] || ["Voice typing stopped. Type it instead.", false];
        failure = { message, blocked };
      };
      rec.onend = () => {
        recognition = null;
        if (failure && !heard) reject(failure);
        else resolve(heard);
      };
      try {
        rec.start();
      } catch {
        recognition = null;
        reject({ message: "Voice typing couldn't start. Type it instead.", blocked: false });
      }
    });
  }

  function stop() {
    if (recognition) recognition.stop();
  }

  // Ask for the mic once, on the click that picks up the call, so the prompt never eats call time.
  async function askForMic() {
    if (!Recognition || !navigator.mediaDevices) return false;
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      stream.getTracks().forEach((track) => track.stop());
      return true;
    } catch {
      return false;
    }
  }

  return { canListen: Boolean(Recognition), askForMic, listen, stop, speak, hush, voices: () => voices };
})();
