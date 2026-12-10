# Источники записей и моделей

В браузере показаны автор, источник и ссылка на лицензию для каждой позиции. Реестр [sources.json](../data/sources.json) содержит оригинальные страницы, адреса аудио и смещения для обработки. [recordings.json](../data/recordings.json) добавляет вычисленные признаки и путь к фрагменту. Теги настроения в базовом индексе размечены при отборе записей. Темп, энергия, тембр, эмбеддинги и оценка вокала вычислены из аудио.

## Фрагменты

Фрагменты обрезаны до 25 секунд, перекодированы в MP3 и снабжены коротким нарастанием и затуханием. Лицензия на каждый фрагмент соответствует указанной для записи. Аудиоматериалы, музыкальные модели и код имеют отдельные условия использования. Для курсового проекта с некоммерческими условиями источников используются следующие записи.

| Источник и автор | Записи | Лицензия |
|---|---|---|
| Scott Buckley Music Library, Scott Buckley | I Walk With Ghosts, Signal to Noise, Undertow, The Long Dark, Hiraeth, Machina, Emergent, Tears in Rain, The Miracle of Flight, Snowfall | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) |
| Incompetech, Kevin MacLeod | Darkest Child, Fluidscape, Sneaky Snitch, Floating Cities | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) |
| ccMixter, grapes feat. J Lang & Morusque | [I dunno](https://ccmixter.org/files/grapes/16626) | [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/) |
| Free Music Archive, Nine Inch Nails | [Discipline](https://freemusicarchive.org/music/Nine_Inch_Nails/The_Slip/Discipline/), [Echoplex](https://freemusicarchive.org/music/Nine_Inch_Nails/The_Slip/Echoplex/) с альбома The Slip | [CC BY-NC-SA 3.0 US](https://creativecommons.org/licenses/by-nc-sa/3.0/us/) |

[Scott Buckley Music Library](https://www.scottbuckley.com.au/library/)  
[Правила указания авторства Incompetech](https://incompetech.com/music/royalty-free/faq.html)  
[Лицензия The Slip, Creative Commons](https://wiki.creativecommons.org/Case_Studies/Nine_Inch_Nails_The_Slip)

## Модели

Веса MSD MusiCNN и классификатора Voice/Instrumental предоставлены Music Technology Group, Universitat Pompeu Fabra, автор метаданных Pablo Alonso. Веса ONNX включены в исходном виде под [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/). [Условия использования моделей](https://essentia.upf.edu/licensing_information.html).

- [MusiCNN ONNX](https://essentia.upf.edu/models/feature-extractors/musicnn/msd-musicnn-1.onnx)
- [Voice/Instrumental ONNX](https://essentia.upf.edu/models/classification-heads/voice_instrumental/voice_instrumental-msd-musicnn-1.onnx)

## Пересборка

Скачайте подтверждённые записи по адресам из реестра, проверьте лицензии и сохраните каждую в локальную папку под именем `<id>.mp3`. Источник `analyzed_from` указан для записей, полученных из открытой архивной копии. Запустите:

```bash
python scripts/build_index.py data/sources.json /path/to/audio
```

Программа построит векторы и 25-секундные фрагменты. Полные исходные записи в архиве проекта отсутствуют.

## Дополнительный индекс Free Music Archive

[Public FMA dataset](https://github.com/mdeff/fma) предоставляет архив аудио `fma_medium.zip` и метаданные `fma_metadata.zip`. Импортёр соединяет обработанные метаданные, оригинальную ссылку и URL лицензии из raw CSV с реально существующим аудиоэлементом ZIP. Субжанры сохранены в назначенном автором датасета виде. Лицензия metadata FMA и лицензии самих песен относятся к разным файлам.

Импорт допускает CC BY, CC BY-SA, CC BY-NC и CC BY-NC-SA из проверяемых записей FMA. Лицензии ND, неясные и отсутствующие исключаются. Это академическая некоммерческая поставка. Для каждого фрагмента сохранены указание автора, работа, лицензия и исходная страница. MP3 урезаны до 25 секунд и перекодированы, фрагменты с SA распространяются на условиях соответствующего оригинала. Изображения FMA в поставку не копируются. 
     
Импорт открывает выбранные ZIP через стандартные HTTP Range-запросы к официальному зеркалу или из локальных файлов. Кандидаты чередуются по верхним жанрам. Вариант `--focus` выбирает официальные поджанры. Файл проверяется при декодировании FFmpeg, а при чтении по диапазонам проверяется контрольная сумма ZIP. Признаки строятся из фрагмента, результат пишется атомарно после каждой партии. Повторный запуск продолжает по уже имеющимся ID. Хэши звука и нормализованные идентичности устраняют дубликаты.

```bash
# Начальный пакет сбалансированных верхних жанров
python scripts/fma_import.py --metadata-cache .fma-cache --limit 240 --workers 4
# Добавить поджанры, которые понадобились для проверки
python scripts/fma_import.py --metadata-cache .fma-cache --limit 319 --workers 4 --focus "Ambient Electronic" "Post-Punk" "Rap" "IDM" "Trip-Hop" "Lo-Fi" "Metal" "Drone" "Soundtrack" "Funk" "Jazz: Vocal" "Experimental Pop" "Indie-Rock" "Shoegaze" "Novelty"
# Расширить до 2000 индексированных FMA-записей при доступе к зеркалу или ZIP
python scripts/fma_import.py --metadata-cache .fma-cache --limit 2000 --workers 4
```

Локальные архивы можно указать параметрами `--metadata /path/fma_metadata.zip --audio /path/fma_medium.zip`. Значение `--limit` — количество FMA-записей после импорта, а не количество новых файлов за запуск. Расширение до 2 000 требует подходящего корпуса, сетевого трафика, времени вычислений и места для фрагментов. Суммарный каталог после расширения также содержит исходные записи из `recordings.json`.

## Модели фото и текста

- MobileNetV2, ONNX Model Zoo, Apache-2.0. [Карточка модели и предобработка](https://huggingface.co/onnxmodelzoo/mobilenetv2-12).
- Multilingual E5-small, intfloat, MIT. В поставке используется квантованный ONNX от Xenova вместе с токенизатором. [Модель](https://huggingface.co/intfloat/multilingual-e5-small) · [ONNX-файлы](https://huggingface.co/Xenova/multilingual-e5-small).
- Список классов ImageNet взят из [PyTorch Hub](https://github.com/pytorch/hub/blob/master/imagenet_classes.txt). Весовые файлы включены в архив. Скрипт восстановления проверяет SHA-256 перед установкой.
