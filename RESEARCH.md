# 先行研究と採用理由

調査日 2026年12月1日。数値は各研究の評価条件での報告値です。Phase 1 の同条件実測は [RESULTS.md](RESULTS.md) にあります。

| 候補 | 公開重みと利用条件 | 認識精度と対象 | Windows CPU・ストリーミング・日本語 |
|---|---|---|---|
| **IML-Spikeformer**（Song ほか、2025年オンライン公開、2026年誌面） | 英語 LibriSpeech の重みあり。Hugging Face の重みカードは MIT。GitHub 全体のライセンスは確認できず、一部ファイルに Apache-2.0 ヘッダー。 | 著者配布結果では LibriSpeech test-clean WER 3.4%、test-other 7.9%。論文の中国語 AISHELL-1 は CER 6.0%。 | 本実装の CTC 経路を Windows CPU で検証。対称な距離減衰と全発話自己注意を使うため非因果。日本語には語彙と再学習が必要。 [論文](https://doi.org/10.1109/TNNLS.2025.3615971) · [公式コード](https://github.com/Pooookeman/IML-Spikeformer) · [重みと結果](https://huggingface.co/Poookeman/IML-Spikeformer/tree/39b5e5e08454f357e78dd4d2375e88befcd2c5d8/checkpoints/asr_transformer_HierDecayv2_woBias_XavierInit_Qv7) |
| **Idiap SPARSE**（Bittar・Garner、2024） | BSD-3-Clause。学習・分析のコードは公開。公式リポジトリで連続音声用の配布重みを確認できず。 | TIMIT の音素認識、LibriSpeech の連続認識など。著者の博士論文に LibriSpeech test-clean WER 9.5% の設定がある。 | PyTorch の AdLIF を CPU に移植可能。公開の発話単位認識をそのままストリームとして検証していない。小型の因果 AdLIF と日本語 CTC を組む出発点。 [リポジトリ](https://github.com/idiap/sparse) · [ライセンス](https://github.com/idiap/sparse/blob/main/LICENSES/BSD-3-Clause.txt) · [論文](https://arxiv.org/abs/2404.14024) · [博士論文](https://publications.idiap.ch/downloads/papers/2024/Bittar_THESIS_2024.pdf#page=142) |
| **Idiap SpArch**（Bittar・Garner、2022） | BSD-3-Clause。ローカルの学習済み実験を再開するコードあり。公式配布の連続認識重みを確認できず。 | 単語・コマンド分類。SSC の RadLIF 正解率77.40%。文の WER とは比較できない。 | PyTorch で実験可能。固定クラス分類器をそのまま日本語の文章認識には転用できない。 [リポジトリ](https://github.com/idiap/sparch) · [ライセンス](https://github.com/idiap/sparch/blob/main/LICENSES/BSD-3-Clause.txt) · [論文](https://doi.org/10.3389/fnins.2022.865897) |
| **sherpa-onnx**（k2-fsa） | ランタイムは Apache-2.0。Zipformer や Whisper の ONNX 重みを配布。各重みの規約は別。 | ANN 推論ランタイム。認識精度は選択モデル・データに依存する。Phase 1 では英語 small Zipformer と tiny.en を実測。 | Windows CPU、オンラインとオフラインの両系統に対応。日本語 ReazonSpeech Zipformer はオフラインモデルとして掲載されており、教師候補。 [コードとライセンス](https://github.com/k2-fsa/sherpa-onnx) · [モデル一覧](https://k2-fsa.github.io/sherpa/onnx/pretrained_models/index.html) · [日本語モデル](https://k2-fsa.github.io/sherpa/onnx/pretrained_models/offline-transducer/zipformer-transducer-models.html) |

## 2026年の追加候補

- **Bio-Inspired Auditory Processing: Coupling Parallel Resonate-and-Fire Dynamics with Ternary Recurrent Networks for Speech Recognition**。3値の再帰重みとスパイクを組み合わせ、LibriSpeech test-clean の WER を小・中・大モデルで8.09%、7.04%、6.44%と報告。公開チェックポイントを確認できなかったため今回の実行候補から外しました。 [論文](https://arxiv.org/abs/2610.29720)
- **Spiking Neural Networks Incrementally Track Firing-Rate Networks**。LIF-Stream は前状態を再利用する ANN→SNN 変換をストリーミング ASR にも評価。論文が示す GitHub リポジトリは確認日時点で取得できませんでした。 [論文](https://arxiv.org/abs/2611.27322) · [論文記載のコード先](https://github.com/snhucs/LIF-Stream)
- **Surrogate Gradient Spiking Neural Networks as Encoders for Large Vocabulary Continuous Speech Recognition** は連続認識で LSTM エンコーダを SNN に置き換えた研究です。後続フェーズでは GRU と AdLIF を同じ前処理、語彙、CTC 復号で学習し、発火疎性の効果を切り分けます。 [論文](https://arxiv.org/abs/2212.01187)

## 選択と再現時の差分

公開済みの連続認識重みで実行検証できる IML-Spikeformer を Phase 1 に選びました。IEEE 論文のエネルギー値は演算種別と発火率に基づく推計です。配布 PyTorch コードは密な演算を実行し、CPU の高速化を計測するには後続の実装が必要です。注意の対称マスクは未来フレームも含むので、短く切って繰り返し呼び出しても因果的ストリーミングにはなりません。 [論文の数式と推計条件](https://arxiv.org/html/2507.07396v1)

- GitHub 固定版では余分な import のコンマ、定義のない `Q_GLU` の import、基底クラスの定義順を補正しました。リポジトリソースと学習済み重みは実行環境に各自取得します。
- 重みには softmax 型の注意で使わない Q/K の発火統計が入っていました。36バッファすべてがゼロであることを実行時に確認して除き、CTC に必要な残りの状態を厳密読み込みします。Q/K の線形射影は使用します。
- ESPnet 202402 の STFT・LogMel を直接呼び、重みに含まれたメル行列、平均、標準偏差を使用。旧 `DefaultFrontend` が追加で読み込む多チャネル強調モジュールを省きました。
- 語彙は重みに付属する設定ファイルから取得し、CTC greedy の繰り返し・blank 除去と BPE 連結を行います。著者結果のビーム探索・言語モデル条件の再現はしていません。

## データとライセンス

- **LibriSpeech** は Vassil Panayotov、Guoguo Chen、Daniel Povey、Sanjeev Khudanpur「LibriSpeech: An ASR corpus based on public domain audio books」（ICASSP 2015）。配布条件は CC BY 4.0。同梱 WAV は test-clean の1発話を FLAC から形式変換しました。実験には同じ test-clean の27発話を使用。 [OpenSLR 配布元](https://www.openslr.org/12) · [評価データのミラー](https://huggingface.co/datasets/openslr/librispeech_asr) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)
- **ReazonSpeech** は日本語約35,000時間。公式の音声コーパスは CDLA-Sharing-1.0 かつ目的制限あり。Apache-2.0 の日本語認識モデルは別配布。初回はデータ全量を取得せず、小さいサブセットと固定検証分割を使う。 [公式ページ](https://research.reazon.jp/projects/ReazonSpeech/) · [データカード](https://huggingface.co/datasets/reazon-research/reazonspeech)
- **JSUT** は単一話者・約10時間の読み上げ。音声の商用利用は配布元への問い合わせが必要で、文書と音声の規約が異なる。日本語フロントエンドの初期疎通に使え、話者汎化は多話者データで測る。 [公式配布元](https://sites.google.com/site/shinnosuketakamichi/publication/jsut) · [論文](https://arxiv.org/abs/1711.00354)
- **Mozilla Common Voice 日本語** は読み上げの多話者データで、v27.0 は CC0。配布ページの話者特定と再ホスト・再共有に関する利用制限にも従う。学習・検証・テストの話者重複は ID で確認する。 [公式データカード](https://mozilladatacollective.com/datasets/cmu5xbhnf00fmnq07z9p3aa70)
- **主なソフトウェア** は ESPnet が Apache-2.0、PyTorch・NumPy・SciPy・psutil が BSD 系、librosa が ISC、SoundFile が BSD-3-Clause（同梱 libsndfile は別条件）、PyYAML が MIT。Whisper のコードと原モデルは MIT、sherpa-onnx と Zipformer 学習実装の icefall は Apache-2.0。変換済みモデル自体のカードは独立したライセンス表示が未確認なので再配布せず、セットアップ時に公開元から取得します。 [ESPnet](https://github.com/espnet/espnet/blob/master/LICENSE) · [PyTorch](https://github.com/pytorch/pytorch/blob/main/LICENSE) · [librosa](https://github.com/librosa/librosa/blob/main/LICENSE.md) · [SoundFile](https://github.com/bastibe/python-soundfile) · [Whisper](https://github.com/openai/whisper/blob/main/LICENSE) · [icefall](https://github.com/k2-fsa/icefall/blob/master/LICENSE) · [Whisper ONNX](https://huggingface.co/csukuangfj/sherpa-onnx-whisper-tiny.en/tree/d026532c022fa99fd789d6b32446a1df7b6bfc43) · [Zipformer ONNX](https://huggingface.co/csukuangfj/sherpa-onnx-zipformer-small-en-2023-06-26/tree/e8add5377a6cb7b629b5a0e08d6afe7a73442814)
