# Score to MIDI

PDF・画像の楽譜をローカルで認識し、BPMを含むMIDIへ変換するWindowsツールです。MusicXMLも保存し、必要ならMuseScoreプロジェクト（.mscz）も作成します。

## 起動

`start.bat` を実行し、楽譜を選んで「変換してMIDIを作成」を押します。既定の保存先は `output` です。MuseScoreプロジェクトはチェックを付けた場合のみ作成します。

対応入力: PDF、PNG/JPG/TIFF/BMP、Audiveris `.omr`、MusicXML `.mxl/.musicxml/.xml`、MuseScore `.mscz/.mscx`、MIDI `.mid/.midi`。

```powershell
py app.py "sample\I am (1).pdf"
py app.py "sample\I am (1).pdf" --output "output" --no-project
```

## BPMと音楽理論レビュー

MIDI生成器はMusicXMLの音価・声部・タイ・連符・移調指定を拍位置に沿って読み、テンポイベントをMIDIへ直接書き込みます。MIDIのテンポ単位は四分音符/分です。たとえば「付点2分音符=72」は216四分音符BPMに換算します。MusicXMLにテンポ指示がない場合は、最初の五線の上を画像OCRで調べます。音価まで読めない数値はレビュー情報に注意を付けます。どこにもテンポがない場合は120 BPMを明示し、レビューに警告します。

変換ごとに `*_theory_review.json` を作ります。調号と音符からの調性候補（相関と信頼度）、声部ごとの音域、拍子、小節の長さの不整合、臨時記号、連符、同時音からの和音候補を確認できます。推定調や和音は修正を強制するものではなく、原譜と照合するための手掛かりです。

PDFは300dpiでページ化して傾き・コントラストを整え、Audiverisで複数ページをまとめて認識します。写真画像（PNG/JPG/BMP）も向き・傾き・コントラストを補正してから処理します。

## セットアップと限界

必要ソフト、OCRデータ、制約は [SETUP.md](SETUP.md) を参照してください。譜面の画質や複雑さによって誤読は残るため、MIDIとMusicXMLを原譜と照合してください。反復記号の展開、特殊な装飾音、四分音より細かい音程は完全な再現を保証しません。

