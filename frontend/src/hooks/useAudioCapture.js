/**
 * useAudioCapture.js — Real-time microphone capture for WebSocket streaming.
 *
 * Uses AudioWorklet with a custom PCM processor to capture raw 16-bit PCM
 * audio at 16kHz in ~100ms chunks.
 *
 * Usage:
 *   const { isCapturing, startCapture, stopCapture, micPermission } = useAudioCapture(sendAudioChunk);
 *   // sendAudioChunk receives { pcm: ArrayBuffer<Int16>, rms: number, sampleRate: number }
 */

import { useState, useRef, useCallback } from 'react';

export default function useAudioCapture(onChunk) {
    const [isCapturing, setIsCapturing] = useState(false);
    const [micPermission, setMicPermission] = useState('prompt'); // 'prompt' | 'granted' | 'denied'
    const [chunkCount, setChunkCount] = useState(0);
    const [lastChunkAt, setLastChunkAt] = useState(null);
    const [lastRms, setLastRms] = useState(0);
    const [captureError, setCaptureError] = useState('');

    const audioContextRef = useRef(null);
    const workletNodeRef = useRef(null);
    const streamRef = useRef(null);
    const onChunkRef = useRef(onChunk);
    onChunkRef.current = onChunk;

    const startCapture = useCallback(async () => {
        try {
            setCaptureError('');

            // Request mic access at 16kHz
            const stream = await navigator.mediaDevices.getUserMedia({
                audio: {
                    sampleRate: 16000,
                    channelCount: 1,
                    echoCancellation: true,
                    noiseSuppression: true,
                    autoGainControl: true,
                },
                video: false,
            });
            streamRef.current = stream;
            setMicPermission('granted');

            // Create AudioContext at 16kHz
            const audioContext = new AudioContext({ sampleRate: 16000 });
            audioContextRef.current = audioContext;

            // Load the PCM processor worklet
            await audioContext.audioWorklet.addModule('/pcm-processor.js');

            // Create worklet node
            const workletNode = new AudioWorkletNode(audioContext, 'pcm-processor');
            workletNodeRef.current = workletNode;
            setChunkCount(0);
            setLastChunkAt(null);
            setLastRms(0);

            // Listen for PCM chunks from the worklet
            workletNode.port.onmessage = (event) => {
                if (!onChunkRef.current) {
                    return;
                }

                const payload = event.data;
                if (payload && payload.pcm) {
                    const rms = typeof payload.rms === 'number' ? payload.rms : 0;
                    const sampleRate = Number.isFinite(payload.sampleRate) ? Number(payload.sampleRate) : 16000;

                    setChunkCount((prev) => prev + 1);
                    setLastChunkAt(Date.now());
                    setLastRms(rms);

                    onChunkRef.current({
                        pcm: payload.pcm,
                        rms,
                        sampleRate,
                    });
                    return;
                }

                // Backward compatibility for older processor payloads.
                setChunkCount((prev) => prev + 1);
                setLastChunkAt(Date.now());
                setLastRms(0);

                onChunkRef.current({
                    pcm: payload,
                    rms: null,
                    sampleRate: 16000,
                });
            };

            // Connect mic → worklet
            const source = audioContext.createMediaStreamSource(stream);
            source.connect(workletNode);
            // Don't connect worklet to destination (we don't want to play back our own mic)

            setIsCapturing(true);
            return true;
        } catch (err) {
            console.error('[AudioCapture] Failed to start:', err);
            setCaptureError(err?.message || 'Failed to start microphone capture.');
            if (err.name === 'NotAllowedError') {
                setMicPermission('denied');
            }
            return false;
        }
    }, []);

    const stopCapture = useCallback(() => {
        // Disconnect worklet
        if (workletNodeRef.current) {
            workletNodeRef.current.disconnect();
            workletNodeRef.current = null;
        }

        // Close AudioContext
        if (audioContextRef.current) {
            audioContextRef.current.close();
            audioContextRef.current = null;
        }

        // Stop mic stream
        if (streamRef.current) {
            streamRef.current.getTracks().forEach(t => t.stop());
            streamRef.current = null;
        }

        setIsCapturing(false);
    }, []);

    return {
        isCapturing,
        micPermission,
        chunkCount,
        lastChunkAt,
        lastRms,
        captureError,
        startCapture,
        stopCapture,
    };
}
