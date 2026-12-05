# Авторство и сторонние компоненты

«Слововод» — Владимир Кабанов, Вайб Селлер Клуб.

Части движка и индикатора записи основаны на [Whisper-Skill](https://github.com/Mobiss11/Whisper-Skill), Copyright (c) 2026 Mobiss11, лицензия MIT. Исходное уведомление сохранено в LICENSE.

Компоненты распознавания и сборки поставляются на условиях собственных лицензий.
- [Python и Tcl/Tk](https://docs.python.org/3/license.html)
- [faster-whisper](https://github.com/SYSTRAN/faster-whisper), [CTranslate2](https://github.com/OpenNMT/CTranslate2) и [ONNX Runtime](https://github.com/microsoft/onnxruntime)
- [PyAV](https://github.com/PyAV-Org/PyAV) и [FFmpeg](https://ffmpeg.org/legal.html)
- [PyInstaller](https://pyinstaller.org/en/stable/license.html)
- Сведения о зависимостях и версиях доступны в requirements.txt и в папке ThirdPartyLicenses переносимого выпуска.

Модели в архив не включены. В первой конфигурации приложение загружает модель [faster-whisper-small](https://huggingface.co/Systran/faster-whisper-small).
