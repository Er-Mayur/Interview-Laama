/**
 * pcm-processor.js — AudioWorkletProcessor for real-time PCM capture.
 *
 * Runs in the AudioWorklet thread.
 * Accumulates raw float32 samples into chunks and posts them
 * as Int16 PCM to the main thread every ~100ms.
 */

class PCMProcessor extends AudioWorkletProcessor {
    constructor() {
        super();
        this._buffer = [];
        this._targetSampleRate = 16000;
        // Keep chunks near 100ms using the actual input sample rate.
        this._bufferSize = Math.max(1, Math.round(sampleRate * 0.1));
    }

    _resampleToTarget(inputSamples) {
        if (sampleRate === this._targetSampleRate) {
            return inputSamples;
        }

        const ratio = sampleRate / this._targetSampleRate;
        const outputLength = Math.max(1, Math.round(inputSamples.length / ratio));
        const output = new Float32Array(outputLength);

        for (let i = 0; i < outputLength; i += 1) {
            const position = i * ratio;
            const index = Math.floor(position);
            const nextIndex = Math.min(index + 1, inputSamples.length - 1);
            const frac = position - index;

            const current = inputSamples[index] || 0;
            const next = inputSamples[nextIndex] || current;
            output[i] = current + ((next - current) * frac);
        }

        return output;
    }

    process(inputs /*, outputs, parameters */) {
        const input = inputs[0];
        if (!input || !input[0]) return true;

        const channelData = input[0]; // mono
        for (let i = 0; i < channelData.length; i++) {
            this._buffer.push(channelData[i]);
        }

        // When we have enough samples, send a chunk
        while (this._buffer.length >= this._bufferSize) {
            const chunk = this._buffer.splice(0, this._bufferSize);
            const inputSamples = Float32Array.from(chunk);
            const resampled = this._resampleToTarget(inputSamples);

            let sumSquares = 0;
            for (let i = 0; i < inputSamples.length; i++) {
                const sample = inputSamples[i];
                sumSquares += sample * sample;
            }
            const rms = Math.sqrt(sumSquares / Math.max(1, inputSamples.length));

            // Convert float32 [-1, 1] to int16 [-32768, 32767]
            const pcm16 = new Int16Array(resampled.length);
            for (let i = 0; i < resampled.length; i++) {
                const s = Math.max(-1, Math.min(1, resampled[i]));
                pcm16[i] = s < 0 ? s * 0x8000 : s * 0x7FFF;
            }

            this.port.postMessage({
                pcm: pcm16.buffer,
                rms,
                sampleRate: this._targetSampleRate,
                inputSampleRate: sampleRate,
            }, [pcm16.buffer]);
        }

        return true;
    }
}

registerProcessor("pcm-processor", PCMProcessor);
