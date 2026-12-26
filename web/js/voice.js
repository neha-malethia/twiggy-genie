// Voice: the browser's speech recognition in, speech synthesis out. Hidden where unsupported.
import {$, toast} from './dom.js';

const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
const canSpeak = 'speechSynthesis' in window;
const SILENCE_MS = 2500;
const mic = $('mic');
const speaker = $('speak');
const input = $('prompt');
let listening = null;

const isReadingAloud = () => speaker.getAttribute('aria-pressed') === 'true';

/** Show words live and keep listening through pauses. Send after a silence or a second tap. */
function listen(onHeard) {
  if (canSpeak) speechSynthesis.cancel(); // don't pick up Genie's own voice
  const recognition = new Recognition();
  const draft = input.value;
  const placeholder = input.placeholder;
  let heard = '';
  let silence;
  const stopSoon = () => {
    clearTimeout(silence);
    silence = setTimeout(() => recognition.stop(), SILENCE_MS);
  };
  recognition.lang = 'en-IN'; // Indian English also catches Hinglish
  recognition.continuous = true;
  recognition.interimResults = true;
  recognition.onstart = () => {
    listening = recognition;
    input.value = '';
    input.placeholder = 'Listening. Tap the mic again when you are done.';
    mic.classList.add('listening');
    mic.setAttribute('aria-label', 'Stop listening and send');
    stopSoon();
  };
  recognition.onresult = event => {
    let interim = '';
    for (const result of [...event.results].slice(event.resultIndex)) {
      if (result.isFinal) heard += result[0].transcript + ' ';
      else interim += result[0].transcript;
    }
    input.value = (heard + interim).trim();
    stopSoon();
  };
  recognition.onerror = event => {
    if (event.error === 'no-speech' || event.error === 'aborted') return;
    toast(event.error === 'not-allowed' ? 'Allow the microphone in your browser to speak your order.'
      : 'Voice input did not work. Type your order instead.');
  };
  recognition.onend = () => {
    clearTimeout(silence);
    const wasListening = listening === recognition;
    listening = null;
    input.placeholder = placeholder;
    mic.classList.remove('listening');
    mic.setAttribute('aria-label', 'Speak your order');
    if (!wasListening) return;
    if (input.value.trim()) onHeard(input.value);
    else input.value = draft;
  };
  recognition.start();
}

/** Sentence by sentence: Chrome cuts one long utterance off after about 15 seconds. */
export function speak(text) {
  if (!isReadingAloud()) return;
  speechSynthesis.cancel();
  for (const part of text.replaceAll('**', '').split(/(?<=[.!?])\s+|\n+/)) {
    if (!part.trim()) continue;
    const utterance = new SpeechSynthesisUtterance(part.trim());
    utterance.lang = 'en-IN';
    speechSynthesis.speak(utterance);
  }
}

export function stopVoice() {
  const recognition = listening;
  listening = null;
  recognition?.abort();
  if (canSpeak) speechSynthesis.cancel();
}

/** onHeard(text) runs when the user finishes speaking. */
export function setUpVoice(onHeard) {
  if (Recognition) {
    mic.hidden = false;
    mic.addEventListener('click', () => {
      if (listening) listening.stop();
      else listen(onHeard);
    });
  }
  if (canSpeak) {
    speaker.hidden = false;
    speaker.addEventListener('click', () => {
      const on = !isReadingAloud();
      speaker.setAttribute('aria-pressed', String(on));
      if (!on) speechSynthesis.cancel();
    });
  }
}
