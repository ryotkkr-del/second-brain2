# SNN 音声認識

著者が公開した IML-Spikeformer の重みを使い、Windows CPU で英語 WAV を文字起こしする再現用 CLI です。認識には、マルチレベルスパイクを持つ18層エンコーダと、学習済み CTC 出力層を使います。同じ CLI から、Whisper tiny.en と軽量 Zipformer の INT8 版も比較できます。

公開モデルの自己注意は未来フレームも参照するため、上記の方式は発話全体を入力とします。因果的な AdLIF のチャンク処理とマイク用 CLI は Phase 2 の試作で扱います。現状は実用判定に達していません。 [ストリーミング試作](STREAMING.md) · [最新の精度評価](EMISSION.md) · [これまでの CTC 実験](GUIDED.md) · [音響前処理と GRU 対照](ACOUSTIC.md) · [実用判定の基準](READINESS.md) · [開発計画](PLAN.md) · [研究と採用理由](RESEARCH.md)

## Windows で実行

### 日本語モデルの比較測定

新しい比較対象は日本語の逐次認識モデル Vosk small JA 0.22 です。設計の採否と SNN の再設計順序は [開発計画](PLAN.md) に記載しています。以下は既存のセットアップ済み仮想環境に追加する手順です。モデル ZIP を展開し、そのディレクトリを指定します。取得した ZIP の SHA-256 は `efa092d280153a77615e9e0c7d7283e93e600de3d19d3bec686c57ef19d52eac` でした。 [モデル配布元・Apache 2.0](https://alphacephei.com/vosk/models)

```powershell
$py = ".venv/Scripts/python.exe"
& $py -m pip install vosk==0.3.45
$env:OPENBLAS_NUM_THREADS = "1"
$env:OMP_NUM_THREADS = "1"
& $py -m snnasr.ja_baseline --model assets/vosk-model-small-ja-0.22 --manifest data/ja/manifest.json --output ja-run.json
```

マニフェストは `[{"id":"sample","audio":"sample.wav","text":"確認した正解文"}]` の形式で、音声はマニフェストのディレクトリからの相対パスです。今回の8件は Google FLEURS（Conneau ほか、CC BY 4.0）の `data/ja_jp/audio/test.tar.gz` の先頭から `test.tsv` に対応する音声を取り、ファイル名（第2列）で正解文（第3列）を照合しました。収録 ID は結果 JSON に記録しています。CER は Unicode NFKC と casefold を適用して空白・句読点を除いた全文字の編集数を、正解の総文字数で割ります。読みが同じで表記が異なる語も採点対象です。 [データ配布元](https://huggingface.co/datasets/google/fleurs)・[発話別の実測結果](results/vosk-ja-pilot.json)

Vosk の低レベル入力用の試験オプション `--level-control` と、入力レベル・付加雑音別の測定手順は [音量調整実験](LEVEL.md) にまとめています。現在のVoskベンチマークでは、20 msごとのPCM変換を認識時間に含めます。

### 日本語 Zipformer で比較する

同じ日本語マニフェストの精度比較には、発話全体を入力する ReazonSpeech Zipformer を使えます。元モデルのライセンスは Apache 2.0 で、配布元の入力長の目安は約30秒です。比較では公式リリースのエンコーダと joiner に INT8、デコーダに FP32 を使用しました。 [モデルカード](https://huggingface.co/reazon-research/reazonspeech-k2-v2)・[公式の推論設定](https://k2-fsa.github.io/sherpa/onnx/pretrained_models/offline-transducer/zipformer-transducer-models.html)

```powershell
$dir = "sherpa-onnx-zipformer-ja-reazonspeech-2024-08-01"
curl.exe -fL -o "$dir.tar.bz2" "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/$dir.tar.bz2"
if ((Get-FileHash "$dir.tar.bz2").Hash -ne "E0981D0D5D7B446D41010831B59091EBF57D2AA7B79980F67CA37AF460B5842D") { throw "Archive checksum mismatch" }
tar -xf "$dir.tar.bz2"
& $py -m snnasr.ja_baseline --backend zipformer --model $dir --manifest data/ja/manifest.json --output zipformer-ja.json
```

### 英語モデルのセットアップと実行

ZIP を展開し、この README があるフォルダーを PowerShell で開きます。検証環境は Windows x64、Python 3.11.9 です。初回セットアップにはインターネット接続と、モデル・依存関係の保存領域が必要です。準備が済むと推論と評価はローカルで完結します。

```powershell
python -m venv .venv
$py = ".venv/Scripts/python.exe"
& $py -m pip install "torch==2.15.0" --index-url https://download.pytorch.org/whl/cpu
& $py -m pip install --no-deps "espnet==202402"
& $py -m pip install -r requirements.txt
& $py -B -m unittest discover -s tests -v
& $py -B -m snnasr prepare
& $py -B -m snnasr transcribe demo/example.wav --threads 3 --output transcript.json
```

`prepare` は約398 MBの重み、設定、著者ソースを指定コミットから取得し、SHA-256 を照合します。上流の読み込みに必要な補正は `assets/runtime` のみに書き出します。既存ファイルの検証に失敗した場合は取得元を確認し、破損したファイルを退避して再取得してください。中断したダウンロードは対象ファイル名に `.part` が付いた状態で残ります。上流との違いは [RESEARCH.md](RESEARCH.md) に記載しています。

ESPnet の `--no-deps` は旧版の学習・音声合成向け依存を含めず、今回使用する推論モジュールだけを構成するためです。PyPI の ESPnet 全体に対する依存チェックでは、この構成の依存関係の差が表示されます。

WAV または FLAC を1発話ずつ指定できます。0.1〜45秒の音声を受け付け、複数チャンネルは平均して16 kHzに変換します。O(T²) の自己注意で長いファイルのメモリ使用量が増えるため、45秒の上限を設けています。発話間の切り分けは呼び出し側で行います。JSON 出力を指定すると文字列、音声長、モデル準備・推論時間を保存します。既存の JSON と入力音声は上書きしません。

同梱の `demo/example.wav` は LibriSpeech test-clean の1発話を FLAC から16-bit PCM WAVへ可逆変換したものです。 [参照文・ID](demo/reference.txt) · [LibriSpeech のクレジットと利用条件](RESEARCH.md#データとライセンス)

## 同一データで評価

[OpenSLR LibriSpeech](https://www.openslr.org/12) の `test-clean.tar.gz` を展開します。以下は `data/LibriSpeech/test-clean` に展開した場合です。27件の発話 ID は同梱しています。

```powershell
New-Item -ItemType Directory -Force run | Out-Null
& $py -B -m snnasr index-librispeech --root data/LibriSpeech/test-clean --ids results/fixture-ids.txt --output run/manifest.json
& $py -B -m snnasr benchmark --manifest run/manifest.json --audio-root data/LibriSpeech/test-clean --output run/iml.json --threads 3 --profile-spikes
```

`benchmark` は `id`、`audio`、`text` と任意の `speaker` を持つ非空の JSON 配列を読みます。音声のパスは `--audio-root` からの相対パスです。省略時はマニフェストの親フォルダーを使います。

### INT8 比較モデル

```powershell
& $py -m pip install "sherpa-onnx==2.0.3"
foreach ($backend in "whisper", "zipformer") {
    & $py -B -m snnasr prepare --backend $backend
    & $py -B -m snnasr benchmark --backend $backend --manifest run/manifest.json --audio-root data/LibriSpeech/test-clean --output "run/$backend.json" --threads 3
}
```

Zipformer は英語 small のオフライン版です。既存のオンライン Zipformer は、今後のストリーミング比較で候補にしています。測定条件と実測値は [RESULTS.md](RESULTS.md) を参照してください。

## 学習方法

Phase 1 は公開モデルでの推論のみです。公式モデルを再学習するレシピは ESPnet の `egs2/librispeech/asr1` 用で、LibriSpeech-960 を前提としています。今回の Windows 検証はその学習処理を実行していません。日本語は小規模データで AdLIF/CTC を学習し、必要に応じて教師モデルから蒸留する計画です。Notebook と再開機能の完了条件は [PLAN.md](PLAN.md) に記載しています。 [著者の学習レシピ](https://github.com/Pooookeman/IML-Spikeformer/tree/d0f764aa0e1aece64f3a7484a44de60009d49316)
