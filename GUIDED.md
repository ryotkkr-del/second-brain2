# CTC の空白偏重を調べた実験

前回の AdLIF＋CTC は、未学習データの約99.7%のフレームで空白トークンを選び、英語 WER は100%でした。今回はネットワークと入力特徴を固定し、学習時にだけ教師から文字を出す時刻の手がかりを与えました。 [前回の結果](STREAMING.md)

## 学習と検証

1. 公開 Zipformer small INT8 を、学習用の train-clean-100 の128発話に実行。認識トークンと発話内時刻を取得。
2. 教師トークンの区間を文字数で分け、文字列を正解と単調に対応付ける。正解と一致しない文字は補助損失の対象外とする。対応が近いという仮定を置いた粗い時刻ラベルなので、完全な強制アラインメントとは区別する。
3. 12エポックの2条件を試す。標準条件はフレーム分類4エポックで初期化し、その後は CTC 重み1.0・フレーム分類重み0.3。フレーム分類を強めた条件は初期化6エポック、その後は CTC 0.2・フレーム分類0.8。後者は標準条件の検証結果を見て追加。
4. 学習と話者が重複しない dev-clean 24発話・8話者で、対象エポックと空白 logit の減算値を選ぶ。選択順は最小 CER、次いで最小 WER。同じエポックの同点では絶対値の小さい減算値を採用。
5. 設定確定後、前回と同じ test-clean 27発話・10話者で評価。教師なしモデルについても、同じ検証データで減算値だけを選ぶ対照を用意。

教師が必要なのは学習時です。推論では従来どおりチャンク間で状態を引き継ぐ学生モデルだけを読み込みます。時刻取得のフィールドは sherpa-onnx の推論 API を使用しています。 [トークン時刻 API](https://k2-fsa.github.io/sherpa/onnx/c-api/html/structSherpaOnnxOfflineRecognizerResult.html)

## 再現

[STREAMING.md](STREAMING.md) の手順で学習用マニフェストを作り、OpenSLR の dev-clean と test-clean を展開します。収録データの取得元と条件は [RESEARCH.md](RESEARCH.md) を参照してください。

```powershell
$py = ".venv/Scripts/python.exe"
& $py -m pip install "sherpa-onnx==2.0.3"
& $py -B -m snnasr prepare --backend zipformer
& $py -B -m snnasr index-librispeech --root data/LibriSpeech/dev-clean --ids results/guided-dev-ids.txt --output data/LibriSpeech/dev-clean/manifest.json
$train = "data/LibriSpeech/train-clean-100/manifest.json"
$valid = "data/LibriSpeech/dev-clean/manifest.json"
& $py -B -m snnasr.live train --manifest $train --validation $valid --guide-assets assets --out run/guided --epochs 12 --threads 2
& $py -B -m snnasr.live train --manifest $train --validation $valid --guide-assets assets --out run/guided-strong --epochs 12 --warmup 6 --guide-weight 0.8 --ctc-weight 0.2 --threads 1
foreach ($backend in "guided", "guided-strong") {
    & $py -B -m snnasr.live benchmark --manifest data/LibriSpeech/test-clean/manifest.json --checkpoint "run/$backend/checkpoint.pt" --output "run/$backend-test.json" --threads 1
}
```

## 測定と判定

| 設定 | WER | CER | 空白選択フレーム | 空出力 | RTF |
|---|---:|---:|---:|---:|---:|
| [従来学習＋補正なし](results/ctc-plain.json) | 100.00% | 99.29% | 99.72% | 11/27 | 0.026 |
| [従来学習＋空白スコア補正](results/ctc-calibrated.json) | 99.85% | 99.15% | 99.41% | 10/27 | 0.030 |
| [教師時刻・標準](results/ctc-guided.json) | 100.00% | 98.07% | 98.39% | 1/27 | 0.031 |
| [教師時刻・フレーム分類を強化](results/ctc-guided-strong.json) **（検証で選択）** | 100.00% | 95.28% | 10.17% | 0/27 | 0.029 |
| [選択モデルの空白スコア補正を無効化](results/ctc-guided-zero.json) | 100.00% | 95.55% | 20.24% | 0/27 | 0.028 |

検証 CER は標準条件 97.85%、フレーム分類を強めた条件 96.82%。検証で選ばれた重みはエポック 10、空白減算値 1.6 です。教師の時刻情報を作る際には学習用音声だけを使いました。開発セットとテストセットは話者単位で独立しています。

**判定は実用不可です。** CER は前回比 4.00 ポイント低下し、WER は 100.00% でした。 空白選択の低下だけでは、単語が正しく出力されたことを示せません。RTF は WAV をメモリから高速に渡したときの計算時間で、実機の表示遅延・安定性・日本語精度は未計測です。 [実用性の合否基準](READINESS.md)

Windows CPU、1スレッド、20 msチャンクを使用。RTF は各条件1回のため小さな差は判断に使いません。空白割合は同じ WAV を1発話ずつ処理して、復号時に選択されたフレームを別途数えました。検証グリッドと発話別結果を保存しています。 [検証設定の選択](results/guided-selection.json) · [補正のみの検証](results/stream-calibration.json) · [標準学習ログ](results/guided-training.json) · [強化条件の学習ログ](results/guided-strong-training.json) · [空白フレーム診断](results/guided-blank-diagnostics.json)

上流時刻の整合性、教師と正解が異なるときの除外、連続する同文字、補正時に元の logits を保持することを追加で検証し、既存分を含む14テストが通過しました。 [テストログ](results/guided-test-log.txt)
