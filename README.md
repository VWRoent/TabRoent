# TabRoent

コード譜を入力すると、指定BPMで「1コード = 1ストローク」再生できる **Windows向け GUI アプリ**です。  
Python版（`TabRoent_v1_0_0.py`）に加えて、**Windows用 `.exe`** として GitHub で配布する想定で作っています。

- X: https://x.com/VioWaveRoentgen  
- YouTube: https://www.youtube.com/channel/UCTL56kZGMFKH7lkXI3ehLdA?sub_confirmation=1

---

## 主な機能

- **コード譜再生（1コード = 1ストローク）**
- **BPM / Beats/Slot**（1スロットあたりの拍数）指定
- **Key変更**
  - 全体キー（Key変更時にコード譜を自動トランスポーズするオプション）
  - 範囲選択トランスポーズ（Selection transpose）
- **トーン選択**（Sine / Triangle / Saw / Acoustic Guitar / Electric Guitar / Piano-ish / Music Box）
- **Strum**（ダウン/アップ方向、時間幅 ms）
- **Offbeat Octave Down**（裏拍にオク下を追加）
- **2-Octave Layer**（Root only / All notes、Up/Down）
- **コード末尾の記号でレイヤー追加**
  - `.` … **オク上(+12)レイヤーを強制追加**
  - `,` … **オク下(-12)レイヤーを強制追加**
  - ※ どちらも **Root only / All notes の判定は「2-Octave Layer の Root/All 設定」に従います**
- **エクスポート**
  - **MIDI**（基本的なコードブロック出力：Strum/Offbeat/Octaveレイヤーは反映しません）
  - **WAV**
  - **MP3**（ffmpeg が必要）

---

## 動作環境

- Windows 10/11 推奨
- Python版を動かす場合:
  - Python 3.10+ 推奨（3.12/3.13 でも可）
  - `numpy` 必須

---

## インストール（Python版）

```bash
pip install numpy
python TabRoent_v1_0_0.py
```

---

## 使い方

1. テキスト欄にコード譜を入力（空白区切り）
2. BPM、Beats/Slot、Tone、Strumなどを調整
3. **Play** で再生（停止は **Stop**）
4. 必要なら Export で MIDI/WAV/MP3 を出力

### Play Mode

- **Sequential**  
  コードごとに生成→再生。再生位置がハイライトされます。
- **Wave**  
  全体を生成して一時WAVに保存→ `winsound` の非同期再生。**Stop が即時に効きます。**

### 記号（入力ルール）

- `R` … 休符
- `~` … タイ（直前コードを伸ばす）
- `>` … カット（短く切る）
- `+` / `-` … アタック強弱（例: `G+` / `G-`）
- `^` … そのコードだけ Strum 方向を反転
- `.` … そのコードだけ **オク上レイヤー追加**
- `,` … そのコードだけ **オク下レイヤー追加**

例:
```
C  Am  F.  G,
Dm7  G7^  Cmaj7~
R  F>  G
```

---

## .trt ファイル形式（TabRoent形式）

`.trt` で保存すると、**先頭行に設定情報**が入ります（JSON）。  
この行が無いファイルを読み込んだ場合、設定は上書きしません。

---

## MP3 出力について（ffmpeg）

MP3 出力は **ffmpeg が PATH にあること**が必要です。

- 例: `ffmpeg -version` がコマンドプロンプトで通る状態

---

## Windows向け exe 配布（PyInstaller 例）

例（コンソール無し・単体 exe）:

```bash
pyinstaller --onefile --noconsole TabRoent_v1_0_0.py
```

- `dist/TabRoent_v1_0_0.exe` が生成されます
- MP3 出力を使う場合は、利用者側にも **ffmpeg（PATH設定済み）** が必要です  
  （同梱したい場合は同梱配布/README追記をご検討ください）

---

## ライセンス

BSD 2-Clause License（簡略化BSD 2条項）  
詳しくは `LICENSE` を参照してください。

---

## クレジット

- 制作者: VWRoent（紫波レント）
- 使用技術: ChatGPT
- X: https://x.com/VioWaveRoentgen
- YouTube: https://www.youtube.com/channel/UCTL56kZGMFKH7lkXI3ehLdA?sub_confirmation=1
