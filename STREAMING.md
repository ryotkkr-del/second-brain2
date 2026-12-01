# Phase 2 因果ストリーミング試作

公開 IML-Spikeformer はオフライン比較に使います。リアルタイム試作には、約3万パラメータの英語文字 CTC と因果的 AdLIF を追加しました。比較用の英語データで学習する小規模試作です。

## 保持する状態

- 音響フロントエンドは16 kHz、窓400サンプル、ホップ320サンプルの右端揃えです。完全な時間窓を処理し、残りの400サンプル未満だけを次のチャンクへ渡します。終端で残った未処理音声に必要な分だけゼロを足します。未来を使う中心化 STFT や発話全体の正規化は使いません。
- AdLIF は膜電位、適応変数、直前スパイク、読み出しの平滑化状態を更新します。過去フレームの特徴・中間層の再計算はありません。再帰の入力はスパイクで、行列演算は現時点では密です。
- CTC greedy は直前 ID を保持するため、チャンク境界をまたいだ同一 ID を誤って二重出力しません。マイクの終端処理は20 msブロック、約500 msの無音か30秒の長さ上限を使う簡易 RMS 判定です。
- マイク入力は音声を保存しません。コールバックは音声ブロックを有界キューに渡します。欠損や遅延でキューがあふれた場合は失敗として停止します。

## 実行方法

[README](README.md) の Windows 環境を使用します。モデル学習には [LibriSpeech train-clean-100](https://www.openslr.org/12) の発話128件を使いました。抽出する発話 ID は [固定リスト](results/stream-train-ids.txt) に記録しています。

```powershell
$py = ".venv/Scripts/python.exe"
& $py -B -m snnasr index-librispeech --root data/LibriSpeech/train-clean-100 --ids results/stream-train-ids.txt --output data/LibriSpeech/train-clean-100/manifest.json
& $py -B -m snnasr.live train --manifest data/LibriSpeech/train-clean-100/manifest.json --out run/stream --epochs 12 --threads 2
& $py -B -m snnasr.live wav demo/example.wav --checkpoint run/stream/checkpoint.pt --chunk-ms 20
& $py -m pip install "sounddevice==0.5.6"
& $py -B -m snnasr.live mic --checkpoint run/stream/checkpoint.pt
```

任意のデバイス番号は `mic --device 番号` で指定し、Ctrl+C で終了します。テスト集計では [Phase 1 の同じ27発話の ID](results/fixture-ids.txt) から、`index-librispeech` で test-clean ディレクトリ内にマニフェストを生成し、`snnasr.live benchmark --manifest マニフェスト --checkpoint run/stream/checkpoint.pt --output run/stream-test.json` を実行します。

## 実測と判定

**現時点の判定は実用不可です。** Windows CPU 上で英語の128発話・17話者を用いて、31,421パラメータを12エポック学習しました。CTC 損失は6.1375から2.8554に下がりました。学習は約155秒です。 [学習ログ](results/stream-train.json)

| 未学習10話者・27発話、230.385秒 | 実測 |
|---|---:|
| WER | 100.00%（646 / 646） |
| CER | 99.29%（2,926 / 2,947） |
| 空の確定結果 | 11 / 27 |
| チャンク処理 RTF | 0.026 |
| 20 ms チャンクの処理時間 p95 | 0.981 ms |
| 発話終了ごとの RSS 最大観測値 | 279.2 MiB |

WER と CER は [Phase 1](RESULTS.md) と同じテストと正規化を使いました。Phase 2 の速度は1スレッドで、録音を実時間より速くメモリから渡した際のチャンク計算時間です。Phase 1 の3スレッド結果から性能向上率は算出しません。16発話に短い途中出力がありましたが、内容語の初回表示時刻は測定できませんでした。報告の RSS は各クリップ終了時点に取得しており、ピーク RAM の合否には使えません。 [テスト詳細と全文出力](results/stream-test.json)

CTC の greedy 最大確率トークンは、未学習発話で99.72%、学習済み16発話の抜き取りでも99.73%が blank でした。認識の失敗は未学習話者への一般化だけでは説明できません。発火の有無を利用した推論最適化を評価する前に、文字に対応する時刻分布を学べるようにする必要があります。 [診断 JSON](results/stream-diagnostics.json)

ユニットテストは全10件通過。実際に学習した重みでも、発話一括と不等長チャンクで679フレームの logits が最大差 $9.54\times 10^{-7}$ で一致しました。Windows 既定入力から約2秒間に98ブロック・31,360サンプルを受け取り、PortAudio の警告フラグは0でした。マイク試験ではブロック数だけ集計し、音声を保存していません。マイクでの認識精度、30分の連続運転、日本語、イベント駆動化による実機 CPU 削減は未検証です。

必須項目を満たさない場合は実用不可とします。 [判定基準](READINESS.md)
