# 日本語逐次認識の入力レベル実験

事前に固定した条件は、Google FLEURS 日本語 dev の配布順で異なる正解文の先頭8発話、Vosk small JA 0.22、主指標は発話を通算した日本語 CER。前回の test 8件との ID・正解文の重複を検査する。個々の話者の独立性は確認できていない。

原音相当と −36 dB の2水準を、付加雑音なし・白色雑音あり（発話全体 RMS 基準の SNR 10 dB）と交差する。同じ波形・同じ雑音実現値で補正をオン・オフする。混合時の飽和を避けるため、同じ発話の4条件に共通のヘッドルームを確保する。動作判定は、低レベル静音の CER が改善し、他の3条件での悪化が各2ポイント以内なら独立データでの追試に進むとする。2ポイントはこの試験の暫定許容幅。会議や雑音除去の評価には実録音が別途必要である。

開発分割の取得が利用上限で実行されず、日本語の合成音声もこの環境から利用できなかった。別途、既存の test 8件から前回の利得診断に使った 10203675650837159328.wav を除く7件で回帰試験を行う。開発分割による判定は保留する。

結果の集計前に、ローカルに保存済みの日本語 Zipformer 配布アーカイブの `test_wavs` に同梱された音声5件と `transcript.txt` を追加の追試に指定した。Vosk で今回初めて評価する音声で、調整値・雑音・合否条件を回帰試験と共通にする。配布サンプルの話者構成や事前学習データとの重複は不明。出典は [sherpa-onnx 日本語モデル配布資料](https://k2-fsa.github.io/sherpa/onnx/pretrained_models/offline-transducer/zipformer-transducer-models.html)。

## 処理と再現

| 入力条件 | FLEURS 回帰7件 CER 補正なし → あり | 配布サンプル5件 CER 補正なし → あり |
|---|---:|---:|
| 通常・雑音追加なし | [22.32% → 21.45%](results/level-0-none.json) | [11.11% → 12.12%](results/release-level-0-none.json) |
| −36 dB・雑音追加なし | [77.97% → 22.32%](results/level--36-none.json) | [70.20% → 13.13%](results/release-level--36-none.json) |
| 通常・白色雑音 | [36.81% → 35.94%](results/level-0-white.json) | [19.70% → 18.18%](results/release-level-0-white.json) |
| −36 dB・白色雑音 | [93.04% → 37.39%](results/level--36-white.json) | [92.42% → 20.71%](results/release-level--36-white.json) |

分母はそれぞれ345文字と198文字。各セットの4条件で ID・正解文・分母を照合し、全96件の出力から編集数を再計算した。−36 dB の条件では、両セットの全発話で、雑音を追加したときも追加しなかったときも編集数が減った。一方、追加5件の通常・雑音追加なしでは 4.wav が6編集から8編集に悪化し、ほかの4発話は同数だった。

**判断は低入力向けの候補として追試を継続。** 5件の追試では事前の許容幅に収まったが、通常・雑音追加なしで悪化があり、標準設定は補正オフとする。次の採否判断には予定した独立開発分割と、低入力・雑音・話者交替を含む実マイク録音を使う。正しい内容語の遅延、処理速度、長時間安定性は未測定。既存テストと補正の因果性・雑音条件の再現性のテストを合わせ、Windows で24件通過した。

### 実装とコマンド

補正を有効にすると、発話先頭は等倍で入力する。20 ms のブロックを処理し終えた時点で、その RMS と直前の推定値の0.96倍の大きい方を次のレベル推定値とする。目標 RMS は0.025、利得の範囲は0〜+24 dB。RMS が 0.00001 以下のブロックでは利得を保持する。決定した利得は次のブロックから適用し、フルスケールを超えるサンプルを制限する。無音や雑音を音声と識別する機能は含まない。

評価では発話 ID の SHA-256 を乱数種にして正規白色雑音を固定した。音量操作は雑音を足した後に波形全体へ適用する。共通のヘッドルームは試験波形の生成に使い、認識時の補正には使わない。補正あり・なしとも16 kHz、20 ms、同じVoskモデル・採点関数を使用。条件を並列に実行したため、この実験の判定対象は精度である。

減衰と補正を浮動小数点波形に適用した後に16ビットPCMへ変換する。実マイクで録音時の量子化や自己雑音によって失われた音声の復元能力は、この方法では測れない。補正状態は発話ごとに初期化するため、話者交替や長時間の利得変動は別評価となる。

[環境・モデルの準備](README.md#日本語モデルの比較測定) の後、配布アーカイブを展開し、次の手順で5件を再評価できる。通常のマニフェストに対して補正ありだけを試す場合は `snnasr.ja_baseline --level-control` を使用する。

```powershell
$clips = "sherpa-onnx-zipformer-ja-reazonspeech-2024-08-01/test_wavs"
$items = @(Get-Content "$clips/transcript.txt" -Encoding utf8 | ForEach-Object {
    $name, $reference = $_ -split '\s+', 2
    @{id=$name; audio=$name; text=$reference}
})
$items | ConvertTo-Json | Set-Content "$clips/manifest.json" -Encoding utf8
$env:OPENBLAS_NUM_THREADS = "1"
$env:OMP_NUM_THREADS = "1"
foreach ($gain in 0,-36) {
    foreach ($noise in "none","white") {
        & .venv/Scripts/python.exe -m snnasr.level_experiment --manifest "$clips/manifest.json" --model assets/vosk-model-small-ja-0.22 --gain-db $gain --noise $noise --output "release-level-$gain-$noise.json"
    }
}
```

7件の回帰試験では、[前回のFLEURSマニフェスト](README.md#日本語モデルの比較測定)に差し替え、`--exclude-id 10203675650837159328.wav` を追加する。
