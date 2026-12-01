# 文字の出力を学習から見直す

前回は、blank のスコア補正を外すと、AdLIF と GRU の両方が英語 test-clean の27発話すべてで空文字を返しました。補正を強めると文字は増えましたが、単語の認識精度は改善しませんでした。 [前回の学習条件](ACOUSTIC.md)

## 今回の学習設定

Zipformer の時刻から作った文字区間を補助教師に使います。各文字の中央1フレームだけを使う設定から、正解と対応した区間内の全フレームを使う設定に変更しました。文字や blank の教師フレーム数を (n_c) として、補助損失に (1/sqrt{n_c}) の重みを付けます。頻出ラベルが損失を占めすぎないようにしつつ、出現頻度が低い文字の重みが極端に大きくならないようにします。

学習時の教師区間は4フレーム、80 ms 後ろにずらします。教師の時刻は単語の一部を表すトークン単位で、区間内の文字境界は等分による近似です。遅延は、モデルが近似境界の直後の音声を見てから文字を出力できるようにするためです。推論は従来と同じ因果モデルと状態付きチャンク処理を使います。80 ms は教師の移動幅で、正しい語が表示されるまでの実測時間とは異なります。

最初の10エポックは区間ラベルの交差エントロピー、残り4エポックは同じ損失に0.10倍の CTC を加えます。全エポックの dev-clean 評価を blank 補正0で行い、WER が最小、同率なら CER が最小のチェックポイントを選びます。train-clean-100 の264発話・23話者、dev-clean の24発話・8話者、test-clean の27発話・10話者は [前回と同じ固定分割](ACOUSTIC.md) です。変更点が複数あるため、精度差から個別の効果は判断できません。

同じ27発話を繰り返し使っているため、このテストは前回との差分確認に使います。実用判定には別の大規模な評価セットでの測定が必要です。 [実用性の合否基準](READINESS.md)

## 未学習話者での結果

| モデルと復号条件 | WER | CER | 何か出力した発話 | 出力文字数の中央値 |
|---|---:|---:|---:|---:|
| [前回 AdLIF・補正なし](results/emission-lif-previous-raw.json) | 100.00% | 100.00% | 0/27 | 0 |
| [前回 AdLIF・補正あり](results/acoustic-lif-test.json) | 99.69% | 85.37% | 27/27 | 16 |
| [今回 AdLIF・補正なし](results/emission-lif-test.json) | 100.15% | 70.78% | 27/27 | 68 |
| [前回 GRU・補正なし](results/emission-gru-previous-raw.json) | 100.00% | 100.00% | 0/27 | 0 |
| [前回 GRU・補正あり](results/acoustic-gru-test.json) | 99.69% | 83.20% | 27/27 | 19 |
| [今回 GRU・補正なし](results/emission-gru-test.json) | 99.85% | 73.94% | 27/27 | 81 |

**実用判定は不合格です。** 前回の補正ありと比べ、AdLIF の CER は14.59ポイント下がり、WER は0.46ポイント悪化しました。AdLIF の WER は正解646語に対して、置換・削除・挿入の合計が647件です。無出力は解消しましたが、文章を読める品質には達していません。

選んだチェックポイントは AdLIF の12エポック目と GRU の10エポック目です。Windows CPU 1スレッドで WAV を20 msずつ投入した場合の RTF は AdLIF 0.130、GRU 0.127でした。正しい単語が表示されるまでの遅延、日本語認識、イベント駆動化による速度差はこの実験では測っていません。 [AdLIF 学習ログ](results/emission-lif-train.json) · [GRU 学習ログ](results/emission-gru-train.json) · [テストと CLI の確認](results/emission-verification.txt)

## 教師ラベルの点検

学習用264発話のフレームラベルを直接 CTC で縮約したところ、遅延なしで WER 1.93%、CER 0.45%、80 msの遅延ありで WER 2.15%、CER 0.50% でした。学習正解で照合済みのラベルを読み出した値です。文字列の欠落を確認できますが、文字と実際の音が合う時刻かどうかはこの測定では分かりません。 [ラベル点検データ](results/emission-guide-oracle.json)

学習に含めた16発話で調べても、AdLIF の WER は100.61%、GRU は99.18%でした。どちらも学習時に見た音声で正しい単語を十分に出せていません。未学習話者への汎化に加え、既知音声への適合が課題です。 [学習発話の診断](results/emission-train-probe.json)

## 再現

[環境構築](README.md) と [固定分割の準備手順](ACOUSTIC.md) に沿ってマニフェストを作成します。記録した比較では教師によるラベル生成を3スレッドで1回行い、両モデルに同じラベルを使用しました。下記は各実行でラベルを再生成します。

```powershell
$py = ".venv/Scripts/python.exe"
$shared = @("--manifest", "data/LibriSpeech/train-clean-100/acoustic-manifest.json",
  "--validation", "data/LibriSpeech/dev-clean/manifest.json", "--guide-assets", "assets", "--guide-threads", "3",
  "--guide-format", "balanced", "--guide-delay-frames", "4", "--epochs", "14",
  "--warmup", "10", "--batch", "12", "--lr", "0.002", "--threads", "1",
  "--guide-weight", "1", "--ctc-weight", "0.10")
& $py -B -m snnasr.live train --architecture mel-gru --hidden 64 --out run/balanced-mel-gru @shared
& $py -B -m snnasr.live train --architecture mel-adlif --hidden 128 --out run/balanced-mel-adlif @shared
foreach ($arch in "mel-gru", "mel-adlif") {
    & $py -B -m snnasr.live benchmark --manifest data/LibriSpeech/test-clean/manifest.json --checkpoint "run/balanced-$arch/checkpoint.pt" --output "run/balanced-$arch-test.json"
}
```
