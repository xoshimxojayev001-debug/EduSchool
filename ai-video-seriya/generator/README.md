# Video generator

`ovoz-matnlari.md` va `post-matnlari.md` fayllaridan har bir qism uchun tayyor Reels video yasaydi.

**Natija** (`../videolar/` papkasida):
- `qism-NN.mp4` — 1080×1920, 30 fps, 45–65 soniya. Ichida: Ali va Zukko animatsiyasi, so'zma-so'z chiqadigan subtitr, sahna almashinuvi, yakunda "Obuna bo'ling" kartasi, yengil fon musiqasi.
- `qism-NN.srt` — har bir gap qaysi soniyada chiqishi. Ovozni shu vaqtlarga moslab yozing.

## Ishga tushirish
```bash
pip install pillow numpy      # ffmpeg ham o'rnatilgan bo'lishi kerak
python3 render.py 1           # 1-qism
python3 render.py 5 6 7       # bir nechta qism
python3 render.py --all       # 50 qismning hammasi
python3 render.py 1 --no-music  # musiqasiz: o'z ovozingiz + Instagram musiqasi uchun
```
Matnni o'zgartirsangiz — `ovoz-matnlari.md`ni tahrirlang va qismni qayta yasang.

## Ovoz qo'shish (CapCut)
1. `qism-NN.mp4`ni CapCut'ga yuklang.
2. `qism-NN.srt`dagi vaqtlarga qarab har bir gapni yozing ("Audio → Record").
3. Musiqa ovozini 20–30% gacha pasaytiring yoki `--no-music` variantidan foydalaning.

## Shrift
`fonts/` ichidagi Nunito shrifti — SIL Open Font License 1.1 (bepul, tijoriy foydalanish mumkin), manba: Google Fonts.
