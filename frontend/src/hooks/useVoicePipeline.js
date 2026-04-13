import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { resolveAiHttpBase } from '../lib/serviceUrls';

const AI_BASE_URL = resolveAiHttpBase();

function pickVoice(voices) {
  if (!Array.isArray(voices) || voices.length === 0) {
    return null;
  }

  const preferred = voices.find((voice) => /en-IN|en-GB|en-US/i.test(voice.lang) && !voice.localService);
  return preferred || voices.find((voice) => /en/i.test(voice.lang)) || voices[0];
}

export default function useVoicePipeline({
  lang = 'en-US',
  mode = 'browser',
  onTranscript,
  onError,
} = {}) {
  const [isListening, setIsListening] = useState(false);
  const [isSpeaking, setIsSpeaking] = useState(false);
  const [interimText, setInterimText] = useState('');
  const [lastError, setLastError] = useState('');
  const [voicesReady, setVoicesReady] = useState(false);

  const recognitionRef = useRef(null);
  const synthesisRef = useRef(typeof window !== 'undefined' ? window.speechSynthesis : null);
  const selectedVoiceRef = useRef(null);
  const mediaRecorderRef = useRef(null);
  const mediaStreamRef = useRef(null);
  const recordedChunksRef = useRef([]);
  const currentMode = mode === 'server' ? 'server' : 'browser';

  const browserRecognitionSupported = useMemo(() => {
    if (typeof window === 'undefined') {
      return false;
    }
    return Boolean(window.SpeechRecognition || window.webkitSpeechRecognition);
  }, []);

  const serverRecordingSupported = useMemo(() => {
    if (typeof window === 'undefined') {
      return false;
    }
    return Boolean(window.MediaRecorder && navigator.mediaDevices?.getUserMedia);
  }, []);

  const hasSpeechRecognition = currentMode === 'server'
    ? serverRecordingSupported
    : browserRecognitionSupported;

  const hasSpeechSynthesis = useMemo(() => {
    return Boolean(synthesisRef.current);
  }, []);

  useEffect(() => {
    if (!hasSpeechSynthesis) {
      return undefined;
    }

      const synthesis = synthesisRef.current;

    const loadVoices = () => {
        const voices = synthesis?.getVoices?.() || [];
      selectedVoiceRef.current = pickVoice(voices);
      setVoicesReady(voices.length > 0);
    };

    loadVoices();
      synthesis?.addEventListener?.('voiceschanged', loadVoices);

    return () => {
        synthesis?.removeEventListener?.('voiceschanged', loadVoices);
    };
  }, [hasSpeechSynthesis]);

  useEffect(() => {
    if (currentMode !== 'browser' || !browserRecognitionSupported) {
      return;
    }

    const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    const recognition = new Recognition();
    recognition.lang = lang;
    recognition.interimResults = true;
    recognition.continuous = true;
    recognition.maxAlternatives = 1;

    recognition.onstart = () => {
      setIsListening(true);
      setLastError('');
    };

    recognition.onresult = (event) => {
      let finalChunk = '';
      let interimChunk = '';

      for (let i = event.resultIndex; i < event.results.length; i += 1) {
        const text = (event.results[i][0]?.transcript || '').trim();
        if (!text) {
          continue;
        }
        if (event.results[i].isFinal) {
          finalChunk += `${text} `;
        } else {
          interimChunk += `${text} `;
        }
      }

      setInterimText(interimChunk.trim());

      if (finalChunk.trim() && typeof onTranscript === 'function') {
        onTranscript(finalChunk.trim(), false);
      }
      if (interimChunk.trim() && typeof onTranscript === 'function') {
        onTranscript(interimChunk.trim(), true);
      }
    };

    recognition.onerror = (event) => {
      const msg = event?.error ? `Speech recognition error: ${event.error}` : 'Speech recognition failed.';
      setLastError(msg);
      if (typeof onError === 'function') {
        onError(msg);
      }
    };

    recognition.onend = () => {
      setIsListening(false);
      setInterimText('');
    };

    recognitionRef.current = recognition;
  }, [browserRecognitionSupported, currentMode, lang, onError, onTranscript]);

  const transcribeServerBlob = useCallback(async (blob) => {
    const formData = new FormData();
    formData.append('file', blob, 'speech.webm');

    const response = await fetch(`${AI_BASE_URL}/voice/transcribe?language=en`, {
      method: 'POST',
      body: formData,
    });

    if (!response.ok) {
      const payload = await response.json().catch(() => ({}));
      throw new Error(payload?.detail || 'Server transcription failed.');
    }

    return response.json();
  }, []);

  const startListening = useCallback(() => {
    if (isListening) {
      return;
    }

    if (currentMode === 'browser') {
      if (!recognitionRef.current) {
        return;
      }
      try {
        recognitionRef.current.start();
      } catch {
        // Browser throws if start is called while active.
      }
      return;
    }

    if (!serverRecordingSupported) {
      return;
    }

    navigator.mediaDevices.getUserMedia({ audio: true })
      .then((stream) => {
        const recorder = new MediaRecorder(stream, { mimeType: 'audio/webm' });
        mediaStreamRef.current = stream;
        mediaRecorderRef.current = recorder;
        recordedChunksRef.current = [];

        recorder.ondataavailable = (event) => {
          if (event.data && event.data.size > 0) {
            recordedChunksRef.current.push(event.data);
          }
        };

        recorder.onstart = () => {
          setIsListening(true);
          setLastError('');
        };

        recorder.onstop = async () => {
          setIsListening(false);
          const blob = new Blob(recordedChunksRef.current, { type: 'audio/webm' });
          recordedChunksRef.current = [];

          mediaStreamRef.current?.getTracks?.().forEach((track) => track.stop());
          mediaStreamRef.current = null;

          try {
            const result = await transcribeServerBlob(blob);
            const text = String(result?.text || '').trim();
            if (text && typeof onTranscript === 'function') {
              onTranscript(text, false);
            }
          } catch (error) {
            const msg = error?.message || 'Server transcription failed.';
            setLastError(msg);
            if (typeof onError === 'function') {
              onError(msg);
            }
          }
        };

        recorder.start(300);
      })
      .catch((error) => {
        const msg = error?.message || 'Microphone access denied.';
        setLastError(msg);
        if (typeof onError === 'function') {
          onError(msg);
        }
      });
  }, [currentMode, isListening, onError, onTranscript, serverRecordingSupported, transcribeServerBlob]);

  const stopListening = useCallback(() => {
    if (currentMode === 'browser') {
      if (!recognitionRef.current || !isListening) {
        return;
      }
      recognitionRef.current.stop();
      return;
    }

    if (mediaRecorderRef.current && isListening) {
      mediaRecorderRef.current.stop();
      mediaRecorderRef.current = null;
    }
  }, [currentMode, isListening]);

  const speakWithBrowserFallback = useCallback((text, options = {}) => {
    if (!hasSpeechSynthesis || !text || !String(text).trim()) {
      return;
    }

    const utterance = new SpeechSynthesisUtterance(String(text).trim());
    utterance.lang = options.lang || lang;
    utterance.rate = typeof options.rate === 'number' ? options.rate : 1;
    utterance.pitch = typeof options.pitch === 'number' ? options.pitch : 1;
    utterance.volume = typeof options.volume === 'number' ? options.volume : 1;
    utterance.voice = options.voice || selectedVoiceRef.current;

    utterance.onstart = () => setIsSpeaking(true);
    utterance.onend = () => {
      setIsSpeaking(false);
      if (typeof options.onEnd === 'function') {
        options.onEnd();
      }
    };
    utterance.onerror = () => {
      setIsSpeaking(false);
      const msg = 'Text-to-speech playback failed.';
      setLastError(msg);
      if (typeof onError === 'function') {
        onError(msg);
      }
    };

    synthesisRef.current.cancel();
    synthesisRef.current.speak(utterance);
  }, [hasSpeechSynthesis, lang, onError]);

  const speak = useCallback((text, options = {}) => {
    if (!text || !String(text).trim()) {
      return;
    }

    if (currentMode === 'server') {
      setIsSpeaking(true);
      fetch(`${AI_BASE_URL}/voice/synthesize`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text: String(text).trim() }),
      })
        .then(async (response) => {
          if (!response.ok) {
            const payload = await response.json().catch(() => ({}));
            throw new Error(payload?.detail || 'Server TTS failed.');
          }
          return response.json();
        })
        .then((payload) => {
          const audioB64 = payload?.audio_b64;
          if (!audioB64) {
            if (hasSpeechSynthesis) {
              speakWithBrowserFallback(text, options);
              return;
            }
            throw new Error('No audio returned from server TTS.');
          }

          const reportedFormat = String(payload?.format || '').toLowerCase();
          const mimeType = reportedFormat.includes('mp3') || reportedFormat.includes('mpeg')
            ? 'audio/mpeg'
            : reportedFormat.includes('ogg')
              ? 'audio/ogg'
              : 'audio/wav';

          const audio = new Audio(`data:${mimeType};base64,${audioB64}`);
          audio.onended = () => {
            setIsSpeaking(false);
            if (typeof options.onEnd === 'function') {
              options.onEnd();
            }
          };
          audio.onerror = () => {
            setIsSpeaking(false);
            const msg = 'Server TTS playback failed.';
            setLastError(msg);
            if (typeof onError === 'function') {
              onError(msg);
            }
          };
          audio.play();
        })
        .catch((error) => {
          if (hasSpeechSynthesis) {
            speakWithBrowserFallback(text, options);
            return;
          }

          setIsSpeaking(false);
          const msg = error?.message || 'Server TTS failed.';
          setLastError(msg);
          if (typeof onError === 'function') {
            onError(msg);
          }
        });
      return;
    }

    speakWithBrowserFallback(text, options);
  }, [currentMode, hasSpeechSynthesis, onError, speakWithBrowserFallback]);

  const stopSpeaking = useCallback(() => {
    if (currentMode === 'server') {
      setIsSpeaking(false);
      return;
    }

    if (!hasSpeechSynthesis) {
      return;
    }
    synthesisRef.current.cancel();
    setIsSpeaking(false);
  }, [currentMode, hasSpeechSynthesis]);

  useEffect(() => {
      const synthesis = synthesisRef.current;
    return () => {
      recognitionRef.current?.stop?.();
        synthesis?.cancel?.();
      mediaRecorderRef.current?.stop?.();
      mediaStreamRef.current?.getTracks?.().forEach((track) => track.stop());
    };
  }, []);

  return {
    hasSpeechRecognition,
    hasSpeechSynthesis,
    voicesReady,
    isListening,
    isSpeaking,
    interimText,
    lastError,
    startListening,
    stopListening,
    speak,
    stopSpeaking,
  };
}
