# セットアップ（Windows）

- Python 3.10以降
- Audiveris 5.10以降（PDF・画像からMusicXMLを認識）
- MuseScore 4（MSCZを任意出力する場合）
- Tesseract OCR（画像内の速度指示を読む場合）

このPCにはAudiveris 5.11.0、MuseScore 4、Tesseract OCR 5.5.3を導入済みです。`tessdata` にはAudiverisの文字OCRで使うTesseract 4.1.0互換データを置き、別途インストールされたTesseract 5のモデルとは分けています。モデルはTesseract公式データリポジトリ由来です。

Pythonの画像処理依存は次で導入できます。

```powershell
py -m pip install -r requirements.txt
```

`起動.bat` または `py app.py` でアプリを起動します。MIDIは内蔵MusicXML解析エンジンが作るため、MuseScoreのCLIが使えない場合でもMIDIは出力できます。MSCZの作成はMuseScoreの書き出し機能に依存します。認識ログはアプリ内に表示されます。

## OCRデータ

Audiverisはレガシー文字認識モデルを必要とするため、通常のTesseract 5付属モデルだけでは使えません。プロジェクトの `tessdata` に互換モデルを含めています。アプリはAudiveris起動時にその場所を `TESSDATA_PREFIX` として渡します。

## 認識品質

300dpi前後の、濃く印刷された水平な譜面が適しています。傾きとコントラストは自動補正しますが、強い遠近歪み、手書き譜、重なったページは誤読が増えます。調性候補や和音候補は検証支援であり、自動の誤記訂正ではありません。小節長の警告は、弱起・フェルマータ・不完全小節でも出ることがあります。
