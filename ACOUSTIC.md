# 音響前処理と GRU 対照

前回の教師時刻ありモデルは英語 test-clean の27発話で WER 100%、CER 95.28%でした。今回の比較では音響前処理を更新し、AdLIF と GRU をほぼ同じパラメータ数、同じ学習データ・補助教師・復号器で訓練します。 [前回の結果](GUIDED.md)

## 構成と学習

- 16 kHz の音声を25 ms窓・20 msホップで分け、64次元の対数メル特徴を抽出します。
- 64チャネルの因果畳み込みを3段使います。膨張率は1、3、9、各段のカーネルサイズは5です。推論では層ごとの必要な過去入力と、再帰層の状態を保持します。畳み込みだけの最大過去文脈は52フレームで、未来フレームを参照しません。
- 後段に AdLIF 128ユニット、または GRU 64ユニットを接続。両モデルとも英語文字 CTC、greedy 復号です。AdLIF は二値スパイクを発火し、読み出し前にその履歴を平滑化します。計測した再帰行列演算は密です。
- 教師 Zipformer の時刻から正解と対応する文字区間を作ります。今回は各文字区間の中央1フレームに発火ラベルを置き、周囲は blank とします。正解と対応しない箇所は損失から除き、補助損失では blank の重みを0.35にします。ウォームアップ後は補助損失に0.25倍の CTC 損失を足します。

## 診断と未学習話者での評価

同じ4発話を繰り返す診断で、まずモデルが既知の音声から正しい文字列を学べるかを見ます。この診断の精度は訓練発話上の値です。未学習評価用の学習は train-clean-100 の264発話・23話者、約57分を使用し、個別に選んだ dev-clean 24発話・8話者からエポックと blank スコア補正値を選びます。評価は従来と同じ test-clean 27発話・10話者です。 [研究とデータ利用条件](RESEARCH.md) · [検証発話 ID](results/guided-dev-ids.txt) · [テスト発話 ID](results/fixture-ids.txt)

### 同じ4発話を覚えられるか

| 訓練条件 | AdLIF WER | GRU WER | AdLIF CER | GRU CER |
|---|---:|---:|---:|---:|
| [CTC のみ・100更新](results/acoustic-overfit.json) | 100.00% | 100.00% | 97.20% | 97.20% |
| [CTC のみ・180更新](results/acoustic-ctc-overfit.json) | 93.75% | 100.00% | 88.81% | 79.72% |
| [時刻ラベルで初期化＋CTC・180更新](results/acoustic-peak-overfit.json) | 25.00% | 6.25% | 7.69% | 1.40% |

この結果は4発話への適合度です。教師による時刻の補助と損失の重みをまとめて変えたため、どの変更が単独で効いたかは未判定です。

### 未学習話者での結果

| モデル | パラメータ | WER | CER | 出力文字数の中央値 | RTF |
|---|---:|---:|---:|---:|---:|
| [前回の AdLIF](results/ctc-guided-strong.json) | 31,421 | 100.00% | 95.28% | 4 | 0.029 |
| [今回の AdLIF](results/acoustic-lif-test.json) | 90,461 | 99.69% | 85.37% | 16 | 0.125 |
| [今回の GRU](results/acoustic-gru-test.json) | 88,861 | 99.69% | 83.20% | 19 | 0.120 |

**実用判定は不合格です。** 未学習発話の WER は両モデルで同じでした。前回との比較では学習データ、音響前処理、学習手順を変更したため、改善幅を単独の変更に帰属できません。同条件の AdLIF と GRU の比較でも、ユニット数や再帰の働きが異なります。結果は今回のモデルと小規模データに限ります。

検証で選んだエポックは AdLIF 12、GRU 12。RTF は Windows CPU の1スレッドで録音を20 msごとに投入した再生実験。正しい内容語の表示遅延、日本語精度、実マイクでの運転は今回の評価対象に含めていません。 [学習発話 ID](results/acoustic-train-ids.txt) · [AdLIF 学習ログ](results/acoustic-lif-train.json) · [GRU 学習ログ](results/acoustic-gru-train.json) · [テストログ](results/acoustic-test-log.txt)

同じチェックポイントを学習データから等間隔に選んだ16発話にも使いました。 訓練発話の CER は AdLIF 86.88%、GRU 85.58% です。この段階では、学習に使った発話を安定して認識することもできていません。 [訓練発話での診断](results/acoustic-train-probe.json)

## 再現コマンド

[README](README.md) の Windows 環境を作成し、[教師モデル取得とマニフェスト作成の方法](GUIDED.md) に沿って準備します。固定 ID の一覧から `index-librispeech` を使い、対応する分割ディレクトリにマニフェストを保存してください。

```powershell
$py = ".venv/Scripts/python.exe"
$train = "data/LibriSpeech/train-clean-100/acoustic-manifest.json"
$valid = "data/LibriSpeech/dev-clean/manifest.json"
& $py -B -m snnasr index-librispeech --root data/LibriSpeech/train-clean-100 --ids results/acoustic-train-ids.txt --output $train
$shared = @("--manifest", $train, "--validation", $valid, "--guide-assets", "assets",
  "--guide-format", "peaks", "--epochs", "12", "--warmup", "6", "--batch", "12",
  "--lr", "0.002", "--threads", "1", "--guide-weight", "1", "--ctc-weight", "0.25")
& $py -B -m snnasr.live train --architecture mel-adlif --hidden 128 --out run/mel-adlif @shared
& $py -B -m snnasr.live train --architecture mel-gru --hidden 64 --out run/mel-gru @shared
foreach ($arch in "mel-adlif", "mel-gru") {
    & $py -B -m snnasr.live benchmark --manifest data/LibriSpeech/test-clean/manifest.json --checkpoint "run/$arch/checkpoint.pt" --output "run/$arch-test.json"
}
```

SNN 採用の合否は、同水準の認識でイベント駆動化が実機 CPU 時間を減らせるかを含めて判定します。 [実用性の合否基準](READINESS.md)
