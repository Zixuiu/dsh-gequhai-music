#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""quick_corr.py — 快速波形互相关比对（VIP 曲目裁定用）

用法:
  python3 lib/quick_corr.py <基准文件> <候选1> [候选2] ...

说明:
  - 基准 = 用户手机原有文件 / 已知官方文件（非聚合站来源）
  - 候选 = 歌曲海/网易云/酷我下载的待判定文件
  - 互相关 ≥0.85 判官方；<0.40 判非官方；0.40~0.85 疑似不同版本
  - 自动截前 90 秒比对，全偏移搜索（兼容试听从中段开始）
"""
import subprocess, sys
import numpy as np

SR = 11025

def load(p, secs=None):
    cmd = ['ffmpeg', '-v', 'error']
    if secs:
        cmd += ['-t', str(secs)]
    cmd += ['-i', p, '-ac', '1', '-ar', str(SR), '-f', 'f32le', '-']
    return np.frombuffer(subprocess.run(cmd, capture_output=True).stdout, dtype=np.float32).astype(np.float64)

def corr(x, y, win=60 * SR):
    n = 1 << int(np.ceil(np.log2(len(x) + len(y))))
    c = np.fft.irfft(np.fft.rfft(x, n) * np.conj(np.fft.rfft(y, n)), n)
    norm = np.sqrt((x ** 2).sum() * (y ** 2).sum()) + 1e-12
    seg = np.concatenate([c[n - win:], c[:win]])
    return float(seg.max() / norm)

def main():
    if len(sys.argv) < 3:
        print('用法: python3 quick_corr.py <基准文件> <候选1> [候选2] ...')
        sys.exit(1)
    ref = load(sys.argv[1], 90)
    print(f'基准: {sys.argv[1]}')
    print(f'{"候选":<60} {"互相关":>8}  判定')
    print('-' * 90)
    for cand in sys.argv[2:]:
        try:
            c = corr(load(cand, 90), ref)
            verdict = '官方录音' if c >= 0.85 else ('疑似不同版本' if c >= 0.40 else '非官方录音')
            print(f'{cand:<60} {c:>8.3f}  {verdict}')
        except Exception as e:
            print(f'{cand:<60}   错误: {e}')

if __name__ == '__main__':
    main()
