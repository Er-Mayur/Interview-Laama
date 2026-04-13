import { useCallback, useEffect, useRef, useState } from 'react';
import { resolveAiWsBase } from '../lib/serviceUrls';

const WS_BASE = resolveAiWsBase();
const RECONNECT_WINDOW_SECONDS = 180;
const RECONNECT_INTERVAL_MS = 5000;

export default function useInterviewWS({ sessionId, enabled = true, language = 'en' } = {}) {
    const [state, setState] = useState('connecting');
    const [question, setQuestion] = useState('');
    const [questionNumber, setQuestionNumber] = useState(1);
    const [totalQuestions, setTotalQuestions] = useState(1);
    const [connected, setConnected] = useState(false);
    const [aiSpeaking, setAiSpeaking] = useState(false);
    const [error, setError] = useState('');
    const [endReason, setEndReason] = useState('');
    const [warningText, setWarningText] = useState('');
    const [warningKind, setWarningKind] = useState('');
    const [warningQuestionText, setWarningQuestionText] = useState('');
    const [latestInternalTranscript, setLatestInternalTranscript] = useState('');
    const [pace, setPace] = useState('good');
    const [paceWps, setPaceWps] = useState(0);
    const [timer, setTimer] = useState({
        waitingRemaining: null,
        listeningElapsed: null,
        silenceRemaining: null,
        sessionRemaining: null,
        module: 'module_1',
        moduleRemaining: null,
    });
    const [lastFinalizedAnswer, setLastFinalizedAnswer] = useState(null);
    const [repeatCounter, setRepeatCounter] = useState(0);
    const [lastAutosaveAt, setLastAutosaveAt] = useState(null);
    const [disconnectOverlay, setDisconnectOverlay] = useState(false);
    const [reconnectCountdown, setReconnectCountdown] = useState(0);

    const wsRef = useRef(null);
    const stateRef = useRef('connecting');
    const questionNumberRef = useRef(1);
    const reconnectWindowStartedAtRef = useRef(null);
    const reconnectTickRef = useRef(null);
    const reconnectAttemptRef = useRef(null);
    const manualCloseRef = useRef(false);
    const shouldAttemptResumeRef = useRef(false);
    const onAudioDataRef = useRef(null);

    useEffect(() => {
        stateRef.current = state;
    }, [state]);

    useEffect(() => {
        questionNumberRef.current = questionNumber;
    }, [questionNumber]);

    const clearReconnectTimers = useCallback(() => {
        if (reconnectTickRef.current) {
            clearInterval(reconnectTickRef.current);
            reconnectTickRef.current = null;
        }
        if (reconnectAttemptRef.current) {
            clearInterval(reconnectAttemptRef.current);
            reconnectAttemptRef.current = null;
        }
    }, []);

    const send = useCallback((message) => {
        if (wsRef.current?.readyState !== WebSocket.OPEN) {
            return false;
        }
        wsRef.current.send(JSON.stringify(message));
        return true;
    }, []);

    const sendControl = useCallback((event, data = {}) => {
        return send({ type: 'control', event, data });
    }, [send]);

    const handleMessage = useCallback((event) => {
        let msg;
        try {
            msg = JSON.parse(event.data);
        } catch {
            return;
        }

        switch (msg.type) {
            case 'state_change':
                setState(msg.state || 'connecting');
                if (msg.state === 'ended') {
                    setEndReason(String(msg.reason || 'completed'));
                    setDisconnectOverlay(false);
                    setReconnectCountdown(0);
                }
                break;

            case 'question_display':
                setQuestion(String(msg.text || ''));
                setQuestionNumber(Number(msg.question_number || msg.questionNumber || 1));
                setTotalQuestions(Number(msg.total_questions || msg.totalQuestions || 1));
                setWarningText('');
                setWarningKind('');
                setWarningQuestionText('');
                setLatestInternalTranscript('');
                break;

            case 'transcript_internal':
                if (msg.display === false) {
                    setLatestInternalTranscript(String(msg.text || ''));
                }
                break;

            case 'timer':
                setTimer({
                    waitingRemaining: msg.waiting_remaining,
                    listeningElapsed: msg.listening_elapsed,
                    silenceRemaining: msg.silence_remaining,
                    sessionRemaining: msg.session_remaining,
                    module: msg.module || 'module_1',
                    moduleRemaining: msg.module_remaining,
                });
                break;

            case 'warning':
                setWarningText(String(msg.message || ''));
                setWarningKind(String(msg.kind || 'general'));
                setWarningQuestionText(String(msg.question_text || ''));
                break;

            case 'control_ack':
                if (msg.event === 'resume_interview') {
                    if (msg.status === 'ok') {
                        shouldAttemptResumeRef.current = false;
                        setDisconnectOverlay(false);
                        setReconnectCountdown(0);
                        setError('');
                    } else if (msg.status === 'missing') {
                        shouldAttemptResumeRef.current = false;
                        setError('Resume window expired. Please resume the interview from dashboard.');
                    }
                }
                break;

            case 'pace_feedback':
                setPace(String(msg.pace || 'good'));
                setPaceWps(Number(msg.words_per_second || 0));
                break;

            case 'answer_finalized':
                setLastFinalizedAnswer({
                    id: `${Date.now()}-${Math.random().toString(16).slice(2)}`,
                    reason: String(msg.reason || 'silence_timeout'),
                    rawTranscript: String(msg.raw_transcript || ''),
                    correctedTranscript: String(msg.corrected_transcript || ''),
                    noResponse: Boolean(msg.no_response),
                    questionId: String(msg.question_id || ''),
                    questionNumber: Number(msg.question_number || questionNumberRef.current || 1),
                    wordsPerSecond: Number(msg.words_per_second || 0),
                    speakingDurationSec: Number(msg.speaking_duration_sec || 0),
                    module: String(msg.module || 'module_1'),
                });
                break;

            case 'repeat_request':
                setRepeatCounter((prev) => prev + 1);
                break;

            case 'autosave_tick':
                setLastAutosaveAt(Number(msg.saved_at || Math.floor(Date.now() / 1000)));
                break;

            case 'tts_chunk':
                setAiSpeaking(true);
                if (msg.data && onAudioDataRef.current) {
                    onAudioDataRef.current({
                        type: 'chunk',
                        data: msg.data,
                        format: msg.format,
                        sampleRate: msg.sample_rate,
                    });
                }
                break;

            case 'tts_complete':
                if (onAudioDataRef.current) {
                    onAudioDataRef.current({
                        type: 'complete',
                        reason: msg.reason || 'complete',
                    });
                }
                setAiSpeaking(false);
                break;

            case 'tts_cancelled':
                if (onAudioDataRef.current) {
                    onAudioDataRef.current({
                        type: 'cancelled',
                    });
                }
                setAiSpeaking(false);
                break;

            case 'session_end':
                setState('ended');
                setEndReason(String(msg.reason || 'completed'));
                setDisconnectOverlay(false);
                setReconnectCountdown(0);
                break;

            case 'error':
                setError(String(msg.message || 'Voice websocket error'));
                break;

            default:
                break;
        }
    }, []);

    const connect = useCallback(() => {
        if (!enabled || !sessionId) {
            return;
        }

        if (
            wsRef.current
            && (wsRef.current.readyState === WebSocket.OPEN || wsRef.current.readyState === WebSocket.CONNECTING)
        ) {
            return;
        }

        const ws = new WebSocket(`${WS_BASE}/voice/ws`);
        wsRef.current = ws;

        ws.onopen = () => {
            setConnected(true);
            setError('');
            setDisconnectOverlay(false);
            setReconnectCountdown(0);
            clearReconnectTimers();

            sendControl('config', { language });

            if (shouldAttemptResumeRef.current && sessionId) {
                sendControl('resume_interview', { interview_id: sessionId });
            }
        };

        ws.onmessage = handleMessage;

        ws.onerror = () => {
            setError('Voice websocket connection error');
        };

        ws.onclose = () => {
            setConnected(false);
            setAiSpeaking(false);

            if (manualCloseRef.current || stateRef.current === 'ended' || !enabled) {
                return;
            }

            shouldAttemptResumeRef.current = true;
            reconnectWindowStartedAtRef.current = Date.now();
            setDisconnectOverlay(true);
            setReconnectCountdown(RECONNECT_WINDOW_SECONDS);

            clearReconnectTimers();

            reconnectTickRef.current = setInterval(() => {
                const elapsed = Math.floor((Date.now() - reconnectWindowStartedAtRef.current) / 1000);
                const remaining = Math.max(0, RECONNECT_WINDOW_SECONDS - elapsed);
                setReconnectCountdown(remaining);
                if (remaining <= 0) {
                    clearReconnectTimers();
                    setState('ended');
                    setEndReason('reconnect_timeout');
                    setError('Connection lost for too long. Interview should be marked interrupted.');
                }
            }, 1000);

            reconnectAttemptRef.current = setInterval(() => {
                const elapsed = Math.floor((Date.now() - reconnectWindowStartedAtRef.current) / 1000);
                const remaining = RECONNECT_WINDOW_SECONDS - elapsed;
                if (remaining <= 0) {
                    clearReconnectTimers();
                    return;
                }
                connect();
            }, RECONNECT_INTERVAL_MS);
        };
    }, [clearReconnectTimers, enabled, handleMessage, language, sendControl, sessionId]);

    useEffect(() => {
        if (!enabled || !sessionId) {
            return undefined;
        }

        manualCloseRef.current = false;
        connect();

        return () => {
            manualCloseRef.current = true;
            clearReconnectTimers();
            if (wsRef.current?.readyState === WebSocket.OPEN || wsRef.current?.readyState === WebSocket.CONNECTING) {
                wsRef.current.close();
            }
            wsRef.current = null;
        };
    }, [clearReconnectTimers, connect, enabled, sessionId]);

    const sendAudioChunk = useCallback((audioB64, rms = null, sampleRate = null) => {
        const payload = { type: 'audio_chunk', audio_b64: audioB64 };
        if (typeof rms === 'number') {
            payload.rms = rms;
        }
        if (typeof sampleRate === 'number') {
            payload.sample_rate = sampleRate;
        }
        return send(payload);
    }, [send]);

    const startInterviewFlow = useCallback((options = {}) => {
        return sendControl('start_interview', {
            interview_id: sessionId,
            candidate_name: options.candidateName || '',
            question_text: options.questionText || 'Please introduce yourself.',
            question_id: options.questionId || `q-${options.questionNumber || 1}`,
            question_number: options.questionNumber || 1,
            total_questions: options.totalQuestions || 1,
            session_minutes: options.sessionMinutes || 20,
            is_last: Boolean(options.isLast),
        });
    }, [sendControl, sessionId]);

    const promptQuestion = useCallback((options = {}) => {
        return sendControl('question_prompt', {
            question_text: options.questionText || '',
            question_id: options.questionId || '',
            question_number: options.questionNumber || 1,
            total_questions: options.totalQuestions || 1,
            is_last: Boolean(options.isLast),
        });
    }, [sendControl]);

    const wrapQuestion = useCallback((reason = 'answer_finalized') => {
        return sendControl('question_wrap', { reason });
    }, [sendControl]);

    const endInterviewFlow = useCallback((reason = 'manual_end') => {
        return sendControl('session_end', { reason });
    }, [sendControl]);

    const updateConfig = useCallback((updates = {}) => {
        return sendControl('config', updates);
    }, [sendControl]);

    const requestRepeat = useCallback(() => {
        return sendControl('question_wrap', { reason: 'repeat_requested' });
    }, [sendControl]);

    const markInterruptedHandled = useCallback(() => {
        setDisconnectOverlay(false);
        setReconnectCountdown(0);
    }, []);

    const speak = useCallback((text) => {
        if (!text || !String(text).trim()) {
            return false;
        }
        return send({ type: 'speak_stream', text: String(text).trim() });
    }, [send]);

    return {
        state,
        question,
        questionNumber,
        totalQuestions,
        connected,
        aiSpeaking,
        error,
        endReason,
        warningText,
        warningKind,
        warningQuestionText,
        latestInternalTranscript,
        pace,
        paceWps,
        timer,
        lastFinalizedAnswer,
        repeatCounter,
        lastAutosaveAt,
        disconnectOverlay,
        reconnectCountdown,
        send,
        sendControl,
        sendAudioChunk,
        startInterviewFlow,
        promptQuestion,
        wrapQuestion,
        endInterviewFlow,
        updateConfig,
        requestRepeat,
        markInterruptedHandled,
        speak,
        onAudioDataRef,
    };
}
