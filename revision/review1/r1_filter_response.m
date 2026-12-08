function r1_filter_response(outFile)
%R1_FILTER_RESPONSE  Power response of the Stage 3 part 1 filters, by impulse (decision log sec. 11al, check F).
%   r1_filter_response(outFile)   writes freq_hz, log10_power_gain (0.5 Hz steps, 1-60 Hz) to a new CSV.
%   Same functions, settings (stage3_params) and order as stage3_p1_compute_one: high-pass at fsRaw, pop_resample to
%   fsOut, four band-stop filters. No real data are read. Never overwrites.

here = fileparts(mfilename('fullpath'));
addpath(fullfile(fileparts(here), 'stage3'));
assert(~exist(outFile, 'file'), 'output exists, not overwritten: %s', outFile);
if ~exist('pop_eegfiltnew', 'file'), eeglab('nogui'); end
S = stage3_params();
N = 120 * S.fsRaw;                                         % 120 s, longer than every kernel
x = zeros(1, N); x(N / 2 + 1) = 1;                         % an odd sample: kept by the 2:1 resampling
EEG = eeg_emptyset();
EEG.data = x; EEG.srate = S.fsRaw; EEG.nbchan = 1; EEG.trials = 1; EEG.pnts = N; EEG.xmin = 0;
EEG.chanlocs = struct('labels', 'imp');
EEG = eeg_checkset(EEG);
EEG = pop_eegfiltnew(EEG, 'locutoff', S.hpEdge);
EEG = pop_resample(EEG, S.fsOut);
for f0 = S.lineFreqs
    EEG = pop_eegfiltnew(EEG, 'locutoff', f0 - S.notchA, 'hicutoff', f0 + S.notchA, 'revfilt', 1);
end
y = double(EEG.data);
H = abs(fft(y)) * S.fsRaw / S.fsOut;                       % an impulse of 1 at fsRaw has 1/ratio the area at fsOut
f = (0:numel(y) - 1) * S.fsOut / numel(y);
q = (1:0.5:60)';
g = 2 * log10(interp1(f, H, q));
writetable(table(q, g, 'VariableNames', {'freq_hz', 'log10_power_gain'}), outFile);
k = q >= 31 & q <= 40; b = q >= 2 & q <= 40;
fprintf('largest |log10 power gain|: 31-40 Hz %.3g, 2-40 Hz %.3g\n', max(abs(g(k))), max(abs(g(b))));
for v = [2 10 20 31 35 40 44 46 46.5 47 47.5 48 50], fprintf('  %5.1f Hz  %.5f\n', v, g(q == v)); end
end
