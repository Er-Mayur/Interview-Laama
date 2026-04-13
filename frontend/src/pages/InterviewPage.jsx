import { useCallback, useEffect, useRef, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { Mic, PhoneOff, Video, Wifi, WifiOff } from 'lucide-react';
import { sessionApi } from '../services/api';
import { Button } from '../components/ui/button';
import useVoicePipeline from '../hooks/useVoicePipeline';
import useInterviewWS from '../hooks/useInterviewWS';
import useAudioCapture from '../hooks/useAudioCapture';
import { useAuth } from '../context/AuthContext';

const SILENCE_TIMEOUT_SECONDS = 5;
const WAITING_GRACE_SECONDS = 12;
const ENERGY_THRESHOLD = 180;
const MAX_NO_RESPONSE_REPLAYS = 2;
const AUTO_SKIP_ANSWER_TEXT = 'No response provided by candidate.';

function arrayBufferToBase64(buffer) {
  const bytes = new Uint8Array(buffer);
  let binary = '';
  const chunkSize = 0x8000;

  for (let i = 0; i < bytes.length; i += chunkSize) {
    const chunk = bytes.subarray(i, i + chunkSize);
    binary += String.fromCharCode(...chunk);
  }

  return btoa(binary);
}

function base64ToUint8Array(base64) {
  const binary = atob(base64 || '');
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) {
    bytes[i] = binary.charCodeAt(i);
  }
  return bytes;
}

function concatUint8Arrays(chunks) {
  const totalLength = chunks.reduce((sum, chunk) => sum + chunk.length, 0);
  const merged = new Uint8Array(totalLength);
  let offset = 0;
  chunks.forEach((chunk) => {
    merged.set(chunk, offset);
    offset += chunk.length;
  });
  return merged;
}

function normalizeRemainingSeconds(value) {
  const numeric = Number(value);
  if (!Number.isFinite(numeric)) {
    return null;
  }
  return Math.max(0, Math.floor(numeric));
}

function formatClock(seconds) {
  if (!Number.isFinite(seconds)) {
    return '--:--';
  }

  const safeSeconds = Math.max(0, Math.floor(seconds));
  const minutes = Math.floor(safeSeconds / 60);
  const secs = safeSeconds % 60;
  return `${String(minutes).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
}

function escapeRegExp(value) {
  return String(value || '').replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function normalizeSpeechText(value) {
  return String(value || '')
    .toLowerCase()
    .replace(/[^a-z0-9\s]/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
}

function tokenizeSpeech(value) {
  const normalized = normalizeSpeechText(value);
  if (!normalized) {
    return [];
  }
  return normalized.split(' ').filter(Boolean);
}

function isMostlyPromptEcho(candidateText, promptText) {
  const candidateTokens = tokenizeSpeech(candidateText);
  const promptTokens = tokenizeSpeech(promptText);

  if (candidateTokens.length < 4 || promptTokens.length < 4) {
    return false;
  }

  const candidate = candidateTokens.join(' ');
  const prompt = promptTokens.join(' ');

  if (candidate === prompt) {
    return true;
  }

  if (candidate.startsWith(prompt)) {
    return true;
  }

  if (prompt.startsWith(candidate) && candidateTokens.length >= Math.floor(promptTokens.length * 0.55)) {
    return true;
  }

  const promptSet = new Set(promptTokens);
  let overlap = 0;
  for (const token of candidateTokens) {
    if (promptSet.has(token)) {
      overlap += 1;
    }
  }

  const overlapRatio = overlap / candidateTokens.length;
  const coverageRatio = overlap / promptTokens.length;
  return overlapRatio >= 0.82 && coverageRatio >= 0.55;
}

function trimPromptPrefix(candidateText, promptText) {
  const candidateTokens = tokenizeSpeech(candidateText);
  const promptTokens = tokenizeSpeech(promptText);

  if (!candidateTokens.length || !promptTokens.length) {
    return String(candidateText || '').trim();
  }

  let matched = 0;
  const maxPrefix = Math.min(candidateTokens.length, promptTokens.length);
  while (matched < maxPrefix && candidateTokens[matched] === promptTokens[matched]) {
    matched += 1;
  }

  const requiredPrefix = Math.max(4, Math.floor(promptTokens.length * 0.45));
  if (matched >= requiredPrefix) {
    return candidateTokens.slice(matched).join(' ').trim();
  }

  return String(candidateText || '').trim();
}

function stripQuestionEcho(transcript, questionText) {
  const raw = String(transcript || '').trim();
  if (!raw) {
    return '';
  }

  const prompt = String(questionText || '').trim();
  if (!prompt) {
    return raw;
  }

  const rawNorm = normalizeSpeechText(raw);
  const promptNorm = normalizeSpeechText(prompt);

  if (!rawNorm) {
    return '';
  }

  if (!promptNorm) {
    return raw;
  }

  if (rawNorm === promptNorm || isMostlyPromptEcho(raw, prompt)) {
    return '';
  }

  let cleaned = raw.replace(new RegExp(escapeRegExp(prompt), 'ig'), ' ');
  const promptTokens = promptNorm.split(' ').filter((token) => token.length > 2);
  if (promptTokens.length >= 4) {
    const loosePattern = new RegExp(promptTokens.map(escapeRegExp).join('\\W+'), 'ig');
    cleaned = cleaned.replace(loosePattern, ' ');
  }

  cleaned = cleaned.replace(/\s+/g, ' ').trim();
  cleaned = trimPromptPrefix(cleaned, prompt);

  if (!cleaned) {
    return '';
  }

  if (isMostlyPromptEcho(cleaned, prompt)) {
    return '';
  }

  if (isMostlyPromptEcho(raw, prompt)) {
    const cleanedWordCount = tokenizeSpeech(cleaned).length;
    if (cleanedWordCount < 5) {
      return '';
    }
  }

  return cleaned;
}

export default function InterviewPage() {
  const { session_id } = useParams();
  const navigate = useNavigate();
  const { user } = useAuth();

  const [loading, setLoading] = useState(true);
  const [question, setQuestion] = useState('');
  const [questionNumber, setQuestionNumber] = useState(0);
  const [sessionRemainingSeconds, setSessionRemainingSeconds] = useState(null);
  const [answer, setAnswer] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [ending, setEnding] = useState(false);
  const [error, setError] = useState('');
  const [completed, setCompleted] = useState(false);
  const [finalReport, setFinalReport] = useState(null);
  const [retryAction, setRetryAction] = useState('');
  const [showEndConfirm, setShowEndConfirm] = useState(false);
  const [voiceEnabled] = useState(true);
  const [autoReadQuestions] = useState(true);
  const [interimTranscript, setInterimTranscript] = useState('');
  const [voiceEvent, setVoiceEvent] = useState(null);
  const [voiceMode, setVoiceMode] = useState('live');
  const [cameraReady, setCameraReady] = useState(false);
  const [cameraError, setCameraError] = useState('');
  const [cameraRetryCount, setCameraRetryCount] = useState(0);
  const [micPipelineWarning, setMicPipelineWarning] = useState('');
  const [questionPlaybackActive, setQuestionPlaybackActive] = useState(false);

  const processedFinalizedIdRef = useRef('');
  const liveBootstrappedRef = useRef(false);
  const livePromptedKeyRef = useRef('');
  const interruptSentRef = useRef(false);
  const wsEndHandledRef = useRef('');
  const liveCaptureRequestedRef = useRef(false);
  const silenceConfigAppliedRef = useRef(false);
  const liveTtsChunksRef = useRef([]);
  const liveTtsFormatRef = useRef('audio/mpeg');
  const liveTtsAudioRef = useRef(null);
  const liveFallbackSpokenRef = useRef('');
  const noResponseReplayRef = useRef('');
  const startGuardRef = useRef('');
  const userVideoRef = useRef(null);
  const cameraStreamRef = useRef(null);
  const activePromptRef = useRef('');
  const canAcceptTranscriptRef = useRef(false);
  const seenQuestionKeyRef = useRef('');
  const pendingAudioDoneRef = useRef(null);
  const noResponseAttemptsRef = useRef({});
  const autoEndTriggeredRef = useRef(false);

  const liveMode = voiceMode === 'live';

  const voice = useVoicePipeline({
    lang: 'en-US',
    mode: voiceMode,
    onTranscript: (text, isInterim) => {
      if (liveMode && !canAcceptTranscriptRef.current) {
        return;
      }

      const promptText = activePromptRef.current;
      const cleanedText = stripQuestionEcho(text, promptText);

      if (!cleanedText) {
        if (isInterim) {
          setInterimTranscript('');
        }
        return;
      }

      if (isInterim) {
        setInterimTranscript(cleanedText);
        setVoiceEvent({
          id: `${Date.now()}-${Math.random().toString(16).slice(2)}`,
          text: cleanedText,
          isInterim: true,
        });
        return;
      }

      setInterimTranscript('');
      setAnswer((prev) => {
        const trimmedPrev = prev.trim();
        if (!trimmedPrev) {
          return cleanedText;
        }
        return `${trimmedPrev} ${cleanedText}`;
      });
      setVoiceEvent({
        id: `${Date.now()}-${Math.random().toString(16).slice(2)}`,
        text: cleanedText,
        isInterim: false,
      });
    },
    onError: (msg) => {
      const text = String(msg || '');
      if (
        liveMode
        && /text-to-speech playback failed|server tts playback failed/i.test(text)
      ) {
        return;
      }
      setError(msg);
    },
  });
  const speak = voice.speak;
  const browserListening = voice.isListening;
  const hasBrowserRecognition = voice.hasSpeechRecognition;
  const startBrowserListening = voice.startListening;
  const stopBrowserListening = voice.stopListening;

  const ws = useInterviewWS({
    sessionId: session_id,
    enabled: liveMode && voiceEnabled,
    language: 'en',
  });
  const wsConnected = ws.connected;
  const sendWsControl = ws.sendControl;
  const wsUpdateConfig = ws.updateConfig;
  const endInterviewFlow = ws.endInterviewFlow;
  const requestRepeat = ws.requestRepeat;

  const audioCapture = useAudioCapture((payload) => {
    if (!liveMode || !voiceEnabled || !ws.connected) {
      return;
    }

    if (!payload || !payload.pcm) {
      return;
    }

    const base64 = arrayBufferToBase64(payload.pcm);
    ws.sendAudioChunk(base64, payload.rms, payload.sampleRate);
  });

  const wsQuestionText = ws.question || '';
  const wsQuestionAvailable = wsQuestionText.trim().length > 0;
  const displayQuestion = liveMode && wsQuestionAvailable ? wsQuestionText : question;
  const isQuestionAsking = liveMode && ws.connected && (ws.state === 'asking' || questionPlaybackActive);
  const isSystemListening = liveMode && ws.connected && ws.state === 'listening' && !questionPlaybackActive;
  const waitingRemainingSeconds = Number.isFinite(ws.timer.waitingRemaining)
    ? Math.max(0, Math.ceil(ws.timer.waitingRemaining))
    : null;
  const silenceRemainingSeconds = Number.isFinite(ws.timer.silenceRemaining)
    ? Math.max(0, Math.ceil(ws.timer.silenceRemaining))
    : null;
  const activeCountdownSeconds = silenceRemainingSeconds !== null
    ? silenceRemainingSeconds
    : waitingRemainingSeconds;
  const activeCountdownTotal = silenceRemainingSeconds !== null
    ? SILENCE_TIMEOUT_SECONDS
    : WAITING_GRACE_SECONDS;
  const countdownDisplaySeconds = isQuestionAsking
    ? SILENCE_TIMEOUT_SECONDS
    : activeCountdownSeconds;
  const showSilenceCountdown = isQuestionAsking || (isSystemListening && countdownDisplaySeconds !== null);
  const silenceProgressPercent = showSilenceCountdown
    ? (isQuestionAsking
      ? 100
      : Math.max(0, Math.min(100, (countdownDisplaySeconds / activeCountdownTotal) * 100)))
    : 0;
  const silenceCountdownLabel = isQuestionAsking
    ? 'Silence timer'
    : (silenceRemainingSeconds !== null ? 'Silence timer' : 'Start speaking in');

  const showMicWaves = isSystemListening && silenceRemainingSeconds === null;
  const micChunkAgeMs = audioCapture.lastChunkAt ? Date.now() - audioCapture.lastChunkAt : null;
  const micStreamHealthy = Boolean(
    liveMode
    && ws.connected
    && audioCapture.isCapturing
    && micChunkAgeMs !== null
    && micChunkAgeMs <= 3000
  );
  const micRmsDisplay = Number.isFinite(audioCapture.lastRms) ? audioCapture.lastRms.toFixed(4) : '0.0000';
  const hasSessionTimer = Number.isFinite(sessionRemainingSeconds);
  const sessionClock = formatClock(sessionRemainingSeconds);
  const sessionTimerUrgent = hasSessionTimer && sessionRemainingSeconds <= 120;
  const wsSessionMinutes = Math.max(1, Math.ceil((hasSessionTimer ? sessionRemainingSeconds : 20 * 60) / 60));

  const notifyQuestionAudioDone = useCallback(() => {
    if (!liveMode || !voiceEnabled || !wsConnected) {
      return;
    }

    const sent = sendWsControl('question_audio_done', {
      question_number: questionNumber || 1,
    });

    if (sent) {
      pendingAudioDoneRef.current = null;
      return;
    }

    pendingAudioDoneRef.current = {
      questionNumber: questionNumber || 1,
    };
  }, [
    liveMode,
    questionNumber,
    sendWsControl,
    voiceEnabled,
    wsConnected,
  ]);

  useEffect(() => {
    if (!liveMode || !voiceEnabled || !wsConnected || ws.state !== 'asking') {
      return undefined;
    }

    const timer = setInterval(() => {
      const pending = pendingAudioDoneRef.current;
      if (!pending) {
        return;
      }

      const sent = sendWsControl('question_audio_done', {
        question_number: pending.questionNumber,
      });

      if (sent) {
        pendingAudioDoneRef.current = null;
      }
    }, 300);

    return () => clearInterval(timer);
  }, [
    liveMode,
    sendWsControl,
    voiceEnabled,
    ws.state,
    wsConnected,
  ]);

  const handleQuestionPlaybackEnded = useCallback(() => {
    setQuestionPlaybackActive(false);
    notifyQuestionAudioDone();
  }, [notifyQuestionAudioDone]);

  useEffect(() => {
    activePromptRef.current = (displayQuestion || question || '').trim();
  }, [displayQuestion, question]);

  useEffect(() => {
    canAcceptTranscriptRef.current = !liveMode || (
      voiceEnabled
      && wsConnected
      && ws.state === 'listening'
      && !ws.aiSpeaking
      && !questionPlaybackActive
      && !completed
    );
  }, [completed, liveMode, questionPlaybackActive, voiceEnabled, ws.aiSpeaking, ws.state, wsConnected]);

  useEffect(() => {
    if (completed || !hasSessionTimer) {
      return;
    }

    const timer = setInterval(() => {
      setSessionRemainingSeconds((prev) => {
        if (!Number.isFinite(prev)) {
          return prev;
        }
        return prev <= 0 ? 0 : prev - 1;
      });
    }, 1000);

    return () => clearInterval(timer);
  }, [completed, hasSessionTimer]);

  useEffect(() => {
    if (completed || ending || submitting || !hasSessionTimer) {
      return;
    }

    if (sessionRemainingSeconds > 0) {
      return;
    }

    if (autoEndTriggeredRef.current) {
      return;
    }

    autoEndTriggeredRef.current = true;
    setEnding(true);
    setError('');

    const endOnTimeout = async () => {
      try {
        if (liveMode) {
          endInterviewFlow('time_up');
        }

        const res = await sessionApi.end(session_id);
        const data = res.data || {};
        setSessionRemainingSeconds(0);
        setFinalReport(data.finalReport || null);
        setCompleted(true);
        setRetryAction('');
      } catch (err) {
        if (err?.response?.status === 401) {
          navigate('/login');
          return;
        }
        autoEndTriggeredRef.current = false;
        setRetryAction('end');
        setError(err?.response?.data?.message || 'Failed to end interview');
      } finally {
        setEnding(false);
      }
    };

    endOnTimeout();
  }, [
    completed,
    endInterviewFlow,
    ending,
    hasSessionTimer,
    liveMode,
    navigate,
    sessionRemainingSeconds,
    session_id,
    submitting,
  ]);

  useEffect(() => {
    if (!liveMode || !voiceEnabled || !wsConnected) {
      silenceConfigAppliedRef.current = false;
      return;
    }

    if (silenceConfigAppliedRef.current) {
      return;
    }

    wsUpdateConfig({
      energy_threshold: ENERGY_THRESHOLD,
      max_silence_seconds: SILENCE_TIMEOUT_SECONDS,
      waiting_grace_seconds: WAITING_GRACE_SECONDS,
    });
    silenceConfigAppliedRef.current = true;
  }, [liveMode, voiceEnabled, wsConnected, wsUpdateConfig]);

  useEffect(() => {
    if (!liveMode || !voiceEnabled || completed || !ws.connected || !audioCapture.isCapturing) {
      setMicPipelineWarning('');
      return;
    }

    if (audioCapture.captureError) {
      setMicPipelineWarning(audioCapture.captureError);
      return;
    }

    const timer = setInterval(() => {
      const lastChunkAt = Number(audioCapture.lastChunkAt || 0);
      if (!lastChunkAt || Date.now() - lastChunkAt > 3000) {
        setMicPipelineWarning('Microphone is on, but no audio chunks are reaching STT. Check browser mic permission and selected input device.');
        return;
      }
      setMicPipelineWarning('');
    }, 1000);

    return () => clearInterval(timer);
  }, [
    audioCapture.captureError,
    audioCapture.isCapturing,
    audioCapture.lastChunkAt,
    completed,
    liveMode,
    voiceEnabled,
    ws.connected,
  ]);

  const startInterview = useCallback(async () => {
    setLoading(true);
    setError('');

    try {
      const res = await sessionApi.start(session_id);
      const data = res.data || {};
      setSessionRemainingSeconds(normalizeRemainingSeconds(data.session_remaining_seconds));

      if (data.completed) {
        if (data.finalReport) {
          setFinalReport(data.finalReport);
        } else {
          const endRes = await sessionApi.end(session_id);
          setFinalReport(endRes.data?.finalReport || null);
        }
        setSessionRemainingSeconds(0);
        setCompleted(true);
        setRetryAction('');
        return;
      }

      setQuestion(data.question || '');
      setQuestionNumber(data.question_number || 1);
      setRetryAction('');

      liveBootstrappedRef.current = false;
      livePromptedKeyRef.current = '';
      processedFinalizedIdRef.current = '';
      interruptSentRef.current = false;
      wsEndHandledRef.current = '';
      liveCaptureRequestedRef.current = false;
      seenQuestionKeyRef.current = '';
      pendingAudioDoneRef.current = null;
      noResponseAttemptsRef.current = {};
      autoEndTriggeredRef.current = false;
      setQuestionPlaybackActive(Boolean(data.question));
      setShowEndConfirm(false);
    } catch (err) {
      if (err?.response?.status === 401) {
        navigate('/login');
        return;
      }
      setRetryAction('start');
      setError(err?.response?.data?.message || 'Failed to start interview');
    } finally {
      setLoading(false);
    }
  }, [navigate, session_id]);

  useEffect(() => {
    if (
      !liveMode
      || !voiceEnabled
      || completed
      || !wsConnected
      || !voiceEvent
      || ws.state !== 'listening'
      || ws.aiSpeaking
      || questionPlaybackActive
    ) {
      return;
    }

    sendWsControl('transcript', {
      text: voiceEvent.text || '',
      interim: Boolean(voiceEvent.isInterim),
    });
  }, [
    completed,
    liveMode,
    sendWsControl,
    voiceEnabled,
    voiceEvent,
    questionPlaybackActive,
    ws.aiSpeaking,
    ws.state,
    wsConnected,
  ]);

  useEffect(() => {
    const shouldListen = (
      liveMode
      && voiceEnabled
      && !completed
      && wsConnected
      && !ws.disconnectOverlay
      && ws.state === 'listening'
      && !ws.aiSpeaking
      && !questionPlaybackActive
    );

    if (shouldListen && hasBrowserRecognition && !browserListening) {
      startBrowserListening();
      return;
    }

    if ((!shouldListen || !hasBrowserRecognition) && browserListening) {
      stopBrowserListening();
      setInterimTranscript('');
    }
  }, [
    browserListening,
    completed,
    hasBrowserRecognition,
    liveMode,
    questionPlaybackActive,
    startBrowserListening,
    stopBrowserListening,
    voiceEnabled,
    ws.aiSpeaking,
    wsConnected,
    ws.disconnectOverlay,
    ws.state,
  ]);

  useEffect(() => {
    if (!liveMode || completed) {
      return;
    }

    const activeQuestion = (displayQuestion || question || '').trim();
    if (!activeQuestion) {
      return;
    }

    const key = `${questionNumber}:${activeQuestion}`;
    if (seenQuestionKeyRef.current === key) {
      return;
    }

    seenQuestionKeyRef.current = key;
    noResponseReplayRef.current = '';
    liveFallbackSpokenRef.current = '';
    noResponseAttemptsRef.current[key] = 0;
    setAnswer('');
    setInterimTranscript('');
    setVoiceEvent(null);
    setQuestionPlaybackActive(true);
    pendingAudioDoneRef.current = null;
  }, [completed, displayQuestion, liveMode, question, questionNumber]);

  useEffect(() => {
    if (session_id) {
      if (startGuardRef.current === session_id) {
        return;
      }
      startGuardRef.current = session_id;
      startInterview();
    }
  }, [session_id, startInterview]);

  useEffect(() => {
    ws.onAudioDataRef.current = (packet) => {
      if (!packet || typeof packet !== 'object') {
        return;
      }

      if (packet.type === 'chunk' && packet.data) {
        setQuestionPlaybackActive(true);
        liveTtsChunksRef.current.push(base64ToUint8Array(packet.data));
        if (typeof packet.format === 'string') {
          const fmt = packet.format.toLowerCase();
          if (fmt.includes('mp3') || fmt.includes('mpeg')) {
            liveTtsFormatRef.current = 'audio/mpeg';
          } else if (fmt.includes('ogg')) {
            liveTtsFormatRef.current = 'audio/ogg';
          } else {
            liveTtsFormatRef.current = 'audio/wav';
          }
        }
        return;
      }

      if (packet.type === 'complete') {
        if (packet.reason !== 'complete' || liveTtsChunksRef.current.length === 0) {
          if (packet.reason === 'failed') {
            const textForFallback = (displayQuestion || question || '').trim();
            const fallbackKey = `${questionNumber}:${textForFallback}`;
            if (textForFallback && liveFallbackSpokenRef.current !== fallbackKey) {
              liveFallbackSpokenRef.current = fallbackKey;
              setQuestionPlaybackActive(true);
              speak(textForFallback, { onEnd: handleQuestionPlaybackEnded });
            }
          } else if (packet.reason === 'complete') {
            handleQuestionPlaybackEnded();
          }
          liveTtsChunksRef.current = [];
          return;
        }

        const merged = concatUint8Arrays(liveTtsChunksRef.current);
        const b64 = arrayBufferToBase64(merged.buffer);
        liveTtsChunksRef.current = [];

        if (liveTtsAudioRef.current) {
          liveTtsAudioRef.current.pause();
          liveTtsAudioRef.current = null;
        }

        const audio = new Audio(`data:${liveTtsFormatRef.current};base64,${b64}`);
        setQuestionPlaybackActive(true);
        liveTtsAudioRef.current = audio;
        audio.onended = () => {
          liveTtsAudioRef.current = null;
          handleQuestionPlaybackEnded();
        };
        audio.onerror = () => {
          liveTtsAudioRef.current = null;
          const textForFallback = (displayQuestion || question || '').trim();
          const fallbackKey = `${questionNumber}:${textForFallback}`;
          if (textForFallback && liveFallbackSpokenRef.current !== fallbackKey) {
            liveFallbackSpokenRef.current = fallbackKey;
            setQuestionPlaybackActive(true);
            speak(textForFallback, { onEnd: handleQuestionPlaybackEnded });
          }
        };
        audio.play().catch(() => {
          liveTtsAudioRef.current = null;
          const textForFallback = (displayQuestion || question || '').trim();
          const fallbackKey = `${questionNumber}:${textForFallback}`;
          if (textForFallback && liveFallbackSpokenRef.current !== fallbackKey) {
            liveFallbackSpokenRef.current = fallbackKey;
            setQuestionPlaybackActive(true);
            speak(textForFallback, { onEnd: handleQuestionPlaybackEnded });
          }
        });
      }

      if (packet.type === 'cancelled') {
        liveTtsChunksRef.current = [];
        setQuestionPlaybackActive(false);
        if (liveTtsAudioRef.current) {
          liveTtsAudioRef.current.pause();
          liveTtsAudioRef.current = null;
        }
      }
    };
  }, [displayQuestion, handleQuestionPlaybackEnded, question, questionNumber, speak, ws.onAudioDataRef]);

  useEffect(() => {
    if (!liveMode || !voiceEnabled || ws.warningKind !== 'tts') {
      return;
    }

    const textForFallback = (ws.warningQuestionText || displayQuestion || question || '').trim();
    const fallbackKey = `${questionNumber}:${textForFallback}`;
    if (!textForFallback || liveFallbackSpokenRef.current === fallbackKey) {
      return;
    }

    setQuestionPlaybackActive(true);
    liveFallbackSpokenRef.current = fallbackKey;
    speak(textForFallback, { onEnd: handleQuestionPlaybackEnded });
  }, [
    displayQuestion,
    handleQuestionPlaybackEnded,
    liveMode,
    question,
    questionNumber,
    speak,
    voiceEnabled,
    ws.warningKind,
    ws.warningQuestionText,
  ]);

  useEffect(() => {
    return () => {
      if (liveTtsAudioRef.current) {
        liveTtsAudioRef.current.pause();
        liveTtsAudioRef.current = null;
      }
      setQuestionPlaybackActive(false);
    };
  }, []);

  useEffect(() => {
    let cancelled = false;

    const stopCamera = () => {
      if (cameraStreamRef.current) {
        cameraStreamRef.current.getTracks().forEach((track) => track.stop());
        cameraStreamRef.current = null;
      }
      if (userVideoRef.current) {
        userVideoRef.current.srcObject = null;
      }
    };

    const startCamera = async () => {
      if (!navigator.mediaDevices?.getUserMedia) {
        setCameraReady(false);
        setCameraError('Camera is not supported in this browser.');
        return;
      }

      try {
        setCameraError('');

        let stream;
        try {
          stream = await navigator.mediaDevices.getUserMedia({
            video: {
              facingMode: 'user',
              width: { ideal: 1280 },
              height: { ideal: 720 },
            },
            audio: false,
          });
        } catch {
          stream = await navigator.mediaDevices.getUserMedia({
            video: true,
            audio: false,
          });
        }

        if (cancelled) {
          stream.getTracks().forEach((track) => track.stop());
          return;
        }

        cameraStreamRef.current = stream;
        if (userVideoRef.current) {
          userVideoRef.current.srcObject = stream;
          userVideoRef.current.muted = true;
          userVideoRef.current.play().catch(() => {
            // Browser autoplay restrictions can block playback until user interaction.
          });
        }
        setCameraReady(true);
        setCameraError('');
      } catch {
        setCameraReady(false);
        setCameraError('Camera access denied. Allow camera permission to continue this interview layout.');
      }
    };

    if (!completed && !finalReport) {
      startCamera();
    }

    return () => {
      cancelled = true;
      stopCamera();
    };
  }, [cameraRetryCount, completed, finalReport]);

  useEffect(() => {
    if (!cameraReady || !cameraStreamRef.current || !userVideoRef.current) {
      return;
    }

    const videoEl = userVideoRef.current;
    if (videoEl.srcObject !== cameraStreamRef.current) {
      videoEl.srcObject = cameraStreamRef.current;
    }
    videoEl.muted = true;
    videoEl.play().catch(() => {
      // Playback can be blocked until browser receives user interaction.
    });
  }, [cameraReady]);

  useEffect(() => {
    if (!liveMode || !voiceEnabled || completed || ws.state === 'ended') {
      liveCaptureRequestedRef.current = false;
      if (audioCapture.isCapturing) {
        audioCapture.stopCapture();
      }
      return;
    }

    const shouldCapture = (
      ws.connected
      && !ws.disconnectOverlay
      && ws.state === 'listening'
      && !questionPlaybackActive
    );

    if (!shouldCapture) {
      if (audioCapture.isCapturing) {
        audioCapture.stopCapture();
      }
      liveCaptureRequestedRef.current = false;
      return;
    }

    if (
      !audioCapture.isCapturing
      && audioCapture.micPermission !== 'denied'
      && !liveCaptureRequestedRef.current
    ) {
      liveCaptureRequestedRef.current = true;
      audioCapture.startCapture().then((started) => {
        if (!started) {
          liveCaptureRequestedRef.current = false;
        }
      });
    }
  }, [
    audioCapture,
    completed,
    liveMode,
    questionPlaybackActive,
    voiceEnabled,
    audioCapture.micPermission,
    ws.connected,
    ws.disconnectOverlay,
    ws.state,
  ]);

  useEffect(() => {
    if (!liveMode || !voiceEnabled || !ws.connected || completed || !question) {
      return;
    }

    const promptKey = `${questionNumber}:${question}`;
    if (livePromptedKeyRef.current === promptKey) {
      return;
    }

    const payload = {
      questionText: question,
      questionId: `q-${questionNumber}`,
      questionNumber: questionNumber || 1,
      totalQuestions: Math.max(questionNumber || 1, 5),
      isLast: (questionNumber || 1) >= 5,
    };

    setQuestionPlaybackActive(true);

    if (!liveBootstrappedRef.current) {
      ws.startInterviewFlow({
        ...payload,
        candidateName: user?.name || '',
        sessionMinutes: wsSessionMinutes,
      });
      liveBootstrappedRef.current = true;
    } else {
      ws.promptQuestion(payload);
    }

    livePromptedKeyRef.current = promptKey;
  }, [
    completed,
    liveMode,
    question,
    questionNumber,
    user?.name,
    voiceEnabled,
    ws,
    ws.connected,
    ws.promptQuestion,
    ws.startInterviewFlow,
    wsSessionMinutes,
  ]);

  const submitAnswer = useCallback(async (overrideAnswer = null, options = {}) => {
    const effectiveAnswer = typeof overrideAnswer === 'string' ? overrideAnswer.trim() : answer.trim();
    if (!effectiveAnswer || submitting || completed) {
      return;
    }

    setSubmitting(true);
    setError('');

    try {
      const res = await sessionApi.answer(session_id, {
        question,
        answer: effectiveAnswer,
        rawTranscript: options.rawTranscript || effectiveAnswer,
      });
      const data = res.data || {};
      setSessionRemainingSeconds(normalizeRemainingSeconds(data.session_remaining_seconds));

      setAnswer('');
      setInterimTranscript('');

      if (voiceEnabled && data.evaluation?.feedback && !liveMode) {
        speak(data.evaluation.feedback);
      }

      if (data.next_question) {
        setQuestion(data.next_question);
        setQuestionNumber(data.question_number || questionNumber + 1);
        setRetryAction('');
      } else {
        if (liveMode) {
          endInterviewFlow('completed');
        }

        const endRes = await sessionApi.end(session_id);
        const endData = endRes.data || {};
        setSessionRemainingSeconds(0);
        setFinalReport(endData.finalReport || null);
        setCompleted(true);
        setRetryAction('');
      }
    } catch (err) {
      if (err?.response?.status === 401) {
        navigate('/login');
        return;
      }
      setRetryAction('answer');
      setError(err?.response?.data?.message || 'Failed to submit answer');
    } finally {
      setSubmitting(false);
    }
  }, [
    answer,
    completed,
    liveMode,
    navigate,
    question,
    questionNumber,
    session_id,
    speak,
    submitting,
    voiceEnabled,
    endInterviewFlow,
  ]);

  useEffect(() => {
    if (!liveMode) {
      return;
    }

    if (!ws.lastFinalizedAnswer || completed || submitting) {
      return;
    }

    if (processedFinalizedIdRef.current === ws.lastFinalizedAnswer.id) {
      return;
    }

    processedFinalizedIdRef.current = ws.lastFinalizedAnswer.id;

    const activePrompt = (displayQuestion || question || '').trim();
    const rawTranscript = stripQuestionEcho((ws.lastFinalizedAnswer.rawTranscript || '').trim(), activePrompt);
    const correctedTranscript = stripQuestionEcho((ws.lastFinalizedAnswer.correctedTranscript || '').trim(), activePrompt);
    const internalTranscript = stripQuestionEcho((ws.latestInternalTranscript || '').trim(), activePrompt);
    const noResponse = Boolean(ws.lastFinalizedAnswer.noResponse);
    const replayKey = `${questionNumber}:${activePrompt}`;

    if (noResponse || (!correctedTranscript && !rawTranscript)) {
      const fallbackTranscript = correctedTranscript || rawTranscript || internalTranscript;
      const fallbackWordCount = fallbackTranscript.split(/\s+/).filter(Boolean).length;

      if (fallbackTranscript && fallbackWordCount >= 5) {
        noResponseAttemptsRef.current[replayKey] = 0;
        setError('');
        setAnswer(fallbackTranscript);
        setInterimTranscript('');

        submitAnswer(fallbackTranscript, {
          rawTranscript: fallbackTranscript,
          autoTriggered: true,
        });
        return;
      }

      const attempts = Number(noResponseAttemptsRef.current[replayKey] || 0) + 1;
      noResponseAttemptsRef.current[replayKey] = attempts;

      if (attempts > MAX_NO_RESPONSE_REPLAYS) {
        noResponseAttemptsRef.current[replayKey] = 0;
        setError(`No response detected after ${MAX_NO_RESPONSE_REPLAYS} retries. Moving to next question.`);
        setAnswer(AUTO_SKIP_ANSWER_TEXT);
        setInterimTranscript('');
        submitAnswer(AUTO_SKIP_ANSWER_TEXT, {
          rawTranscript: AUTO_SKIP_ANSWER_TEXT,
          autoTriggered: true,
        });
        return;
      }

      setInterimTranscript('');
      liveFallbackSpokenRef.current = '';
      const sent = requestRepeat();
      const activeQuestion = activePrompt;
      const replayAttemptKey = `${replayKey}:${attempts}`;

      if (!sent && activeQuestion && noResponseReplayRef.current !== replayAttemptKey) {
        noResponseReplayRef.current = replayAttemptKey;
        setQuestionPlaybackActive(true);
        speak(activeQuestion, { onEnd: handleQuestionPlaybackEnded });
      }

      setError(`I could not hear your response. Please answer again. (${attempts}/${MAX_NO_RESPONSE_REPLAYS})`);
      return;
    }

    const answerToSend = correctedTranscript || rawTranscript;
    const answerWordCount = answerToSend.split(/\s+/).filter(Boolean).length;

    if (answerWordCount < 3) {
      const attempts = Number(noResponseAttemptsRef.current[replayKey] || 0) + 1;
      noResponseAttemptsRef.current[replayKey] = attempts;

      if (attempts > MAX_NO_RESPONSE_REPLAYS) {
        noResponseAttemptsRef.current[replayKey] = 0;
        setError(`No response detected after ${MAX_NO_RESPONSE_REPLAYS} retries. Moving to next question.`);
        setAnswer(AUTO_SKIP_ANSWER_TEXT);
        setInterimTranscript('');
        submitAnswer(AUTO_SKIP_ANSWER_TEXT, {
          rawTranscript: AUTO_SKIP_ANSWER_TEXT,
          autoTriggered: true,
        });
        return;
      }

      setInterimTranscript('');
      liveFallbackSpokenRef.current = '';
      const sent = requestRepeat();
      const activeQuestion = activePrompt;
      const replayAttemptKey = `${replayKey}:${attempts}`;
      if (!sent && activeQuestion && noResponseReplayRef.current !== replayAttemptKey) {
        noResponseReplayRef.current = replayAttemptKey;
        setQuestionPlaybackActive(true);
        speak(activeQuestion, { onEnd: handleQuestionPlaybackEnded });
      }
      setError(`I could not hear your response. Please answer again. (${attempts}/${MAX_NO_RESPONSE_REPLAYS})`);
      return;
    }

    noResponseAttemptsRef.current[replayKey] = 0;
    setError('');
    setAnswer(answerToSend);
    setInterimTranscript('');

    submitAnswer(answerToSend, {
      rawTranscript: rawTranscript || answerToSend,
      autoTriggered: true,
    });
  }, [
    completed,
    displayQuestion,
    liveMode,
    question,
    questionNumber,
    speak,
    submitAnswer,
    submitting,
      handleQuestionPlaybackEnded,
    ws.lastFinalizedAnswer,
    ws.latestInternalTranscript,
    requestRepeat,
  ]);

  useEffect(() => {
    if (!liveMode || !voiceEnabled) {
      return;
    }

    const reconnectExpired = !ws.connected
      && ws.reconnectCountdown === 0
      && (ws.disconnectOverlay || ws.endReason === 'reconnect_timeout');

    if (!reconnectExpired || completed || interruptSentRef.current) {
      return;
    }

    interruptSentRef.current = true;
    sessionApi.interrupt(session_id)
      .then(() => {
        ws.markInterruptedHandled();
        setError('Due to connectivity issues, the session has been on hold for too long. The interview was marked as interrupted.');
        navigate('/dashboard');
      })
      .catch(() => {
        setError('Failed to mark interview as interrupted. Please retry from dashboard.');
      });
  }, [
    completed,
    liveMode,
    navigate,
    session_id,
    voiceEnabled,
    ws,
    ws.connected,
    ws.disconnectOverlay,
    ws.endReason,
    ws.markInterruptedHandled,
    ws.reconnectCountdown,
  ]);

  useEffect(() => {
    if (!liveMode || completed || ending || ws.state !== 'ended') {
      return;
    }

    const endReason = String(ws.endReason || '');
    if (!endReason || endReason === 'manual_end' || endReason === 'reconnect_timeout') {
      return;
    }

    const marker = `${session_id}:${endReason}`;
    if (wsEndHandledRef.current === marker) {
      return;
    }

    wsEndHandledRef.current = marker;
    setEnding(true);

    sessionApi.end(session_id)
      .then((res) => {
        const data = res.data || {};
        setSessionRemainingSeconds(0);
        setFinalReport(data.finalReport || null);
        setCompleted(true);
        setRetryAction('');
      })
      .catch((err) => {
        if (err?.response?.status === 401) {
          navigate('/login');
          return;
        }
        setRetryAction('end');
        setError(err?.response?.data?.message || 'Failed to end interview');
      })
      .finally(() => {
        setEnding(false);
      });
  }, [completed, ending, liveMode, navigate, session_id, ws.endReason, ws.state]);

  useEffect(() => {
    if (!liveMode || completed) {
      return undefined;
    }

    const key = `mm_live_autosave_${session_id}`;
    const timer = setInterval(() => {
      const snapshot = {
        sessionId: session_id,
        question,
        answer,
        questionNumber,
        savedAt: Date.now(),
      };
      localStorage.setItem(key, JSON.stringify(snapshot));
    }, 20000);

    return () => {
      clearInterval(timer);
    };
  }, [answer, completed, liveMode, question, questionNumber, session_id]);

  useEffect(() => {
    if (!voiceEnabled || !autoReadQuestions || !question || liveMode) {
      return;
    }

    speak(`Question ${questionNumber}. ${question}`);
  }, [voiceEnabled, autoReadQuestions, liveMode, question, questionNumber, speak]);

  useEffect(() => {
    if (!voiceEnabled || !completed || !finalReport || liveMode) {
      return;
    }

    const score = finalReport.overall_score ?? 0;
    speak(`Interview completed. Your overall score is ${score} out of 10.`);
  }, [voiceEnabled, completed, finalReport, liveMode, speak]);

  const requestEndInterview = () => {
    if (ending || completed) {
      return;
    }
    setShowEndConfirm(true);
  };

  const confirmEndInterview = async () => {
    if (ending) {
      return;
    }

    setShowEndConfirm(false);

    setEnding(true);
    setError('');

    try {
      if (liveMode) {
        endInterviewFlow('manual_end');
      }

      const res = await sessionApi.end(session_id);
      const data = res.data || {};
      setSessionRemainingSeconds(0);
      setFinalReport(data.finalReport || null);
      setCompleted(true);
      setRetryAction('');
    } catch (err) {
      if (err?.response?.status === 401) {
        navigate('/login');
        return;
      }
      setRetryAction('end');
      setError(err?.response?.data?.message || 'Failed to end interview');
    } finally {
      setEnding(false);
    }
  };

  const handleRetry = () => {
    if (retryAction === 'start') {
      startInterview();
      return;
    }
    if (retryAction === 'answer') {
      submitAnswer(null, {});
      return;
    }
    if (retryAction === 'end') {
      confirmEndInterview();
    }
  };

  return (
    <div className="relative min-h-screen overflow-hidden bg-slate-950 text-slate-100">
      <div className="pointer-events-none absolute inset-0 bg-[radial-gradient(circle_at_20%_10%,rgba(56,189,248,0.15),transparent_35%),radial-gradient(circle_at_80%_0%,rgba(217,70,239,0.13),transparent_28%),radial-gradient(circle_at_50%_85%,rgba(16,185,129,0.12),transparent_32%)]" />

      {liveMode && ws.disconnectOverlay && (
        <div className="fixed inset-0 z-40 flex items-center justify-center bg-slate-950/70 backdrop-blur-sm">
          <div className="rounded-2xl border border-red-400/40 bg-red-500/15 px-6 py-4 text-center text-red-100 shadow-2xl">
            <p className="text-base font-semibold">Connection lost. Attempting to reconnect...</p>
            <p className="mt-1 text-2xl font-bold tracking-tight">{ws.reconnectCountdown}s</p>
          </div>
        </div>
      )}

      <div className="relative mx-auto flex min-h-screen w-full max-w-[1400px] flex-col px-4 py-6 pb-32 md:px-8">
        {finalReport ? (
          <div className="mx-auto mt-10 w-full max-w-3xl rounded-3xl border border-white/15 bg-slate-900/75 p-6 shadow-2xl backdrop-blur-xl md:p-8">
            <h3 className="text-2xl font-semibold">Final Report</h3>
            <p className="mt-2 text-slate-300">Overall Score: {finalReport.overall_score ?? 0}/10</p>
            <div className="mt-5 space-y-4 text-sm">
              <div>
                <h4 className="font-medium text-slate-100">Strengths</h4>
                <ul className="ml-5 list-disc text-slate-300">
                  {(finalReport.strengths || []).map((item, idx) => (
                    <li key={idx}>{item}</li>
                  ))}
                </ul>
              </div>
              <div>
                <h4 className="font-medium text-slate-100">Weaknesses</h4>
                <ul className="ml-5 list-disc text-slate-300">
                  {(finalReport.weaknesses || []).map((item, idx) => (
                    <li key={idx}>{item}</li>
                  ))}
                </ul>
              </div>
              <div>
                <h4 className="font-medium text-slate-100">Suggestions</h4>
                <ul className="ml-5 list-disc text-slate-300">
                  {(finalReport.suggestions || []).map((item, idx) => (
                    <li key={idx}>{item}</li>
                  ))}
                </ul>
              </div>
            </div>
            <Button className="mt-6" variant="outline" onClick={() => navigate('/dashboard')}>Back to Dashboard</Button>
          </div>
        ) : (
          <>
            <header className="rounded-3xl border border-white/15 bg-slate-900/70 p-6 shadow-2xl backdrop-blur-xl md:p-8">
              <div className="mx-auto w-full max-w-5xl">
                <div className="text-center text-xs font-semibold uppercase tracking-[0.24em] text-slate-300/80">
                  Question {questionNumber || 1}
                </div>
                <div className="mt-3 flex justify-center">
                  <span className={`inline-flex items-center rounded-full border px-3 py-1 text-xs font-semibold uppercase tracking-wide ${sessionTimerUrgent ? 'border-red-300/45 bg-red-500/20 text-red-100' : 'border-cyan-300/45 bg-cyan-500/15 text-cyan-100'}`}>
                    Time Left {sessionClock}
                  </span>
                </div>
                <h1 className="mt-3 text-center text-xl font-semibold leading-relaxed text-slate-100 md:text-3xl">
                  {displayQuestion || question || 'Preparing your interview question...'}
                </h1>
              </div>
            </header>

            {loading && (
              <div className="mt-4 rounded-2xl border border-cyan-300/35 bg-cyan-400/10 px-4 py-3 text-sm text-cyan-100">
                Preparing interview setup...
              </div>
            )}

            {error && (
              <div className="mt-4 rounded-2xl border border-red-400/35 bg-red-500/15 px-4 py-3 text-sm text-red-100">
                <p>{error}</p>
                {retryAction && (
                  <Button size="sm" variant="outline" className="mt-2" onClick={handleRetry}>
                    Retry
                  </Button>
                )}
              </div>
            )}

            <div className="mt-4 grid flex-1 gap-4 md:grid-cols-2">
              <section className="rounded-3xl border border-white/15 bg-slate-900/70 p-4 shadow-xl backdrop-blur-xl">
                <div className="flex items-center justify-between">
                  <div className="inline-flex items-center gap-2 text-sm font-semibold text-slate-100">
                    <Video className="h-4 w-4 text-cyan-300" />
                    User Camera
                  </div>
                  <span className="rounded-full border border-emerald-300/40 bg-emerald-400/15 px-2.5 py-0.5 text-[11px] font-semibold uppercase tracking-wide text-emerald-100">
                    Live
                  </span>
                </div>

                <div className="relative mt-3 min-h-[280px] overflow-hidden rounded-2xl border border-white/10 bg-slate-950 md:min-h-[360px]">
                  {cameraReady ? (
                    <video
                      ref={userVideoRef}
                      autoPlay
                      playsInline
                      muted
                      className="h-full w-full object-cover [transform:scaleX(-1)]"
                    />
                  ) : (
                    <div className="flex h-full min-h-[280px] flex-col items-center justify-center gap-3 px-4 text-center text-sm text-slate-300 md:min-h-[360px]">
                      <p>{cameraError || 'Waiting for camera feed...'}</p>
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        onClick={() => setCameraRetryCount((prev) => prev + 1)}
                      >
                        Retry Camera
                      </Button>
                    </div>
                  )}

                  <div className="absolute left-3 top-3 rounded-full border border-white/15 bg-slate-950/75 px-3 py-1 text-xs font-medium text-slate-100">
                    {user?.name || 'Candidate'}
                  </div>
                  <div className="absolute right-3 bottom-3 rounded-full border border-white/15 bg-slate-950/75 px-3 py-1 text-xs font-medium text-slate-100">
                    Preview only
                  </div>
                  <div className="absolute left-3 bottom-3 inline-flex items-center gap-1.5 rounded-full border border-white/15 bg-slate-950/75 px-3 py-1 text-xs font-medium text-slate-100">
                    <Mic className="h-3.5 w-3.5 text-emerald-300" />
                    {audioCapture.isCapturing && ws.connected ? 'Listening live' : 'Mic standby'}
                  </div>
                </div>
              </section>

              <section className="rounded-3xl border border-white/15 bg-slate-900/70 p-4 shadow-xl backdrop-blur-xl">
                <div className="flex items-center justify-between">
                  <div className="text-sm font-semibold text-slate-100">MockMate AI</div>
                  <span className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-[11px] font-semibold uppercase tracking-wide ${ws.connected ? 'border-emerald-300/40 bg-emerald-400/15 text-emerald-100' : 'border-amber-300/40 bg-amber-400/15 text-amber-100'}`}>
                    {ws.connected ? <Wifi className="h-3.5 w-3.5" /> : <WifiOff className="h-3.5 w-3.5" />}
                    {ws.connected ? 'Connected' : 'Connecting'}
                  </span>
                </div>

                <div className="relative mt-3 flex min-h-[280px] items-center justify-center overflow-hidden rounded-2xl border border-white/10 bg-gradient-to-b from-fuchsia-600/20 via-slate-900 to-slate-950 md:min-h-[360px]">
                  <div className={`absolute h-48 w-48 rounded-full bg-fuchsia-400/30 blur-3xl transition-all duration-300 ${ws.aiSpeaking ? 'scale-110 opacity-100' : 'scale-95 opacity-60'}`} />
                  <div className="relative z-10 flex h-28 w-28 items-center justify-center rounded-full border border-white/25 bg-slate-900/70 text-5xl shadow-2xl">
                    👩
                  </div>
                  <div className="absolute bottom-6 left-1/2 flex -translate-x-1/2 items-end gap-1">
                    {[0, 1, 2, 3, 4, 5, 6].map((idx) => (
                      <span
                        key={idx}
                        className={`w-1.5 rounded-full bg-fuchsia-200/85 ${ws.aiSpeaking ? 'animate-pulse' : ''}`}
                        style={{
                          height: `${ws.aiSpeaking ? 10 + ((idx % 3) * 8) : 6}px`,
                          animationDelay: `${idx * 0.08}s`,
                        }}
                      />
                    ))}
                  </div>
                  <div className="absolute right-3 top-3 rounded-full border border-white/20 bg-slate-950/75 px-3 py-1 text-xs font-medium text-slate-100">
                    {ws.aiSpeaking ? 'Speaking' : 'Listening'}
                  </div>
                </div>

                <div className="mt-3 space-y-2 text-xs text-slate-300">
                  {liveMode && (
                    <div className={`rounded-xl border px-3 py-2 ${micStreamHealthy ? 'border-emerald-300/40 bg-emerald-500/10 text-emerald-100' : 'border-amber-300/40 bg-amber-500/10 text-amber-100'}`}>
                      <div className="flex items-center justify-between gap-2">
                        <span>Mic stream</span>
                        <span className="font-semibold">{micStreamHealthy ? 'Flowing' : 'Waiting for chunks'}</span>
                      </div>
                      <div className="mt-1 text-[11px] text-slate-300">
                        Chunks: {audioCapture.chunkCount} · RMS: {micRmsDisplay}
                      </div>
                    </div>
                  )}
                  {micPipelineWarning && (
                    <div className="rounded-xl border border-amber-300/40 bg-amber-400/12 px-3 py-2 text-amber-100">
                      {micPipelineWarning}
                    </div>
                  )}
                  {ws.warningText && ws.warningKind !== 'tts' && (
                    <div className="rounded-xl border border-amber-300/40 bg-amber-400/12 px-3 py-2 text-amber-100">
                      {ws.warningText}
                    </div>
                  )}
                  {liveMode && (displayQuestion || question) && (
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      className="w-full"
                      onClick={() => {
                        const textToReplay = (displayQuestion || question || '').trim();
                        if (!textToReplay) {
                          return;
                        }

                        // In live mode, ask server to replay so websocket state,
                        // silence timer, and mic gating stay in sync.
                        if (liveMode && ws.connected) {
                          liveFallbackSpokenRef.current = '';
                          const sent = requestRepeat();
                          if (sent) {
                            return;
                          }
                        }

                        // Fallback local replay if websocket repeat could not be sent.
                        setQuestionPlaybackActive(true);
                        speak(textToReplay, { onEnd: handleQuestionPlaybackEnded });
                      }}
                    >
                      Replay question audio
                    </Button>
                  )}
                  {liveMode && !ws.connected && (
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      className="w-full"
                      onClick={() => {
                        setVoiceMode('server');
                        audioCapture.stopCapture();
                        voice.stopListening();
                        voice.stopSpeaking();
                      }}
                    >
                      Use fallback voice mode
                    </Button>
                  )}
                </div>
              </section>
            </div>

            <div className="pointer-events-none fixed inset-x-0 bottom-5 z-30 flex justify-center px-4">
              <div className="pointer-events-auto flex items-center gap-3 rounded-full border border-white/20 bg-slate-900/90 px-4 py-3 shadow-2xl backdrop-blur-xl">
                <div className={`relative flex h-12 w-12 items-center justify-center rounded-full border ${isSystemListening ? 'border-emerald-300/50 bg-emerald-400/20 text-emerald-100' : 'border-white/20 bg-white/5 text-slate-300'}`}>
                  <Mic className="h-5 w-5" />
                  {showMicWaves && (
                    <div className="absolute -right-8 flex items-end gap-1">
                      {[0, 1, 2, 3].map((idx) => (
                        <span
                          key={idx}
                          className="w-1 rounded-full bg-emerald-300/90 animate-pulse"
                          style={{
                            height: `${8 + (idx % 2 ? 10 : 5)}px`,
                            animationDelay: `${idx * 0.08}s`,
                          }}
                        />
                      ))}
                    </div>
                  )}
                </div>

                {showSilenceCountdown && (
                  <div className="min-w-[170px] rounded-2xl border border-amber-300/30 bg-amber-500/12 px-3 py-2 text-xs text-amber-100">
                    <div className="flex items-center justify-between">
                      <span>{silenceCountdownLabel}</span>
                      <span className="font-semibold">{countdownDisplaySeconds}s</span>
                    </div>
                    <div className="mt-1 h-1.5 w-full overflow-hidden rounded-full bg-black/25">
                      <div
                        className="h-full rounded-full bg-amber-300/90 transition-all duration-300"
                        style={{ width: `${silenceProgressPercent}%` }}
                      />
                    </div>
                  </div>
                )}

                <Button
                  type="button"
                  onClick={requestEndInterview}
                  disabled={loading || ending || completed}
                  className="h-12 min-w-[170px] rounded-full bg-red-600 px-6 text-sm font-semibold text-white shadow-[0_0_24px_rgba(239,68,68,0.45)] hover:bg-red-500"
                >
                  <PhoneOff className="mr-2 h-4 w-4" />
                  {loading ? 'Starting...' : ending ? 'Ending...' : 'End Call'}
                </Button>
              </div>
            </div>

            {!liveMode && (
              <section className="mt-4 rounded-2xl border border-white/15 bg-slate-900/65 p-4 backdrop-blur-xl">
                <div className="flex flex-wrap items-center gap-2">
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    onClick={() => {
                      setVoiceMode('live');
                      voice.stopListening();
                      voice.stopSpeaking();
                    }}
                  >
                    Back to live mode
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    variant={voice.isListening ? 'destructive' : 'outline'}
                    disabled={!voice.hasSpeechRecognition}
                    onClick={() => {
                      if (voice.isListening) {
                        voice.stopListening();
                      } else {
                        setError('');
                        voice.startListening();
                      }
                    }}
                  >
                    {voice.isListening ? 'Stop Mic' : 'Start Mic'}
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    disabled={!voice.hasSpeechSynthesis}
                    onClick={() => {
                      const questionText = displayQuestion || question;
                      voice.speak(`Question ${questionNumber}. ${questionText}`);
                    }}
                  >
                    Read Question
                  </Button>
                </div>

                <textarea
                  value={answer}
                  onChange={(e) => setAnswer(e.target.value)}
                  rows={4}
                  className="mt-3 w-full rounded-xl border border-white/20 bg-slate-950/70 px-3 py-2 text-sm text-slate-100"
                  placeholder="Fallback mode: type your answer here if live websocket is unavailable."
                />

                <div className="mt-3 flex items-center justify-between gap-2">
                  <span className="text-xs text-slate-400">
                    {interimTranscript || voice.interimText ? 'Speech detected...' : 'No live transcript shown.'}
                  </span>
                  <Button onClick={() => submitAnswer(null, {})} disabled={submitting || completed}>
                    {submitting ? 'Submitting...' : 'Submit Answer'}
                  </Button>
                </div>
              </section>
            )}
          </>
        )}
      </div>

      {showEndConfirm && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 px-4">
          <div className="w-full max-w-md rounded-lg border border-border bg-background p-5 shadow-lg space-y-4">
            <h3 className="text-base font-semibold">Are you sure you want to terminate the session?</h3>
            <div className="flex items-center justify-end gap-2">
              <Button variant="outline" onClick={() => setShowEndConfirm(false)}>
                No, Continue
              </Button>
              <Button variant="destructive" onClick={confirmEndInterview}>
                Yes, End Interview
              </Button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
