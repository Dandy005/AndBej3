# Bejeweled 3 – clean APK build

Tento repozitár obsahuje GitHub Actions workflow na vyčistenie dodaného APK, vloženie automatického kopírovania `main.pak` pri štarte, opätovné zostavenie a podpísanie APK.

## Čo workflow odstraňuje

- Flurry (`com.flurry`)
- Umeng Analytics / Feedback (`com.mobclick`, `com.feedback`)
- Youmi SDK (`net.youmi` a jeho manifestová reklamná aktivita); vlastný mostík hry sa ponechá kvôli kompatibilite, ale odkazy na Youmi SDK sa odstránia
- Alipay (`com.alipay`, `com.trans.AlipayActivity`, súbor `assets/alipay_plugin231_0901.apk`)
- NDPay (`com.nd`, `com.trans.NdPayActivity`, `NdView`, `PayItemsNd`)
- súvisiace deklarácie v manifeste a pomenované platobné/reklamné zdroje

Odstraňujú sa aj odkazy na tieto triedy v zachovanom smali kóde. Ak skript nájde neznámy alebo nebezpečne nejednoznačný odkaz, build zastaví namiesto toho, aby potichu vytvoril APK s pravdepodobnou chybou.

## Dôležité: vstupné APK nedávaj priamo do Git repozitára

Vstupné APK má približne 136 MB. GitHub odmieta bežné git súbory nad 100 MB, preto ho nahraj ako **GitHub Release asset**:

1. Rozbaľ pôvodný `bejeweled3-rebuilt-apk.zip` a získaj z neho `bejeweled3-rebuilt.apk`.
2. V GitHub repozitári otvor **Releases → Draft a new release**.
3. Vytvor napr. tag `input-v1` a prilož `bejeweled3-rebuilt.apk` ako release asset.
4. Release publikuj a skopíruj priamu URL súboru, ktorá vyzerá napríklad takto:
   `https://github.com/POUZIVATEL/REPO/releases/download/input-v1/bejeweled3-rebuilt.apk`
5. Otvor **Actions → Build cleaned Bejeweled 3 APK → Run workflow**.
6. Vlož URL do poľa `apk_url` a spusti workflow.
7. Po úspešnom dokončení stiahni artifact `bejeweled3-clean-signed-apk`.

URL z časovo obmedzených Azure/Actions odkazov nepoužívaj – po expirácii prestanú fungovať. Release asset URL je vhodnejšia.

## Podpisovanie APK

Workflow vie podpísať APK dočasným kľúčom bez ďalšieho nastavovania. Taký APK sa bude dať nainštalovať, ale ďalšia zostava s iným dočasným kľúčom nebude môcť aktualizovať už nainštalovanú aplikáciu.

Pre trvalé aktualizácie si vytvor vlastný Android keystore a ulož ho v **Settings → Secrets and variables → Actions** pod týmito názvami:

- `SIGNING_KEYSTORE_BASE64` – obsah keystore zakódovaný v Base64
- `SIGNING_STORE_PASSWORD` – heslo keystore
- `SIGNING_KEY_ALIAS` – alias kľúča
- `SIGNING_KEY_PASSWORD` – heslo kľúča (ak je rovnaké ako heslo keystore, môžeš použiť rovnakú hodnotu)

Súkromný keystore ani heslá nevkladaj do repozitára.

## Čo robí bootstrap `main.pak`

Pri štarte Android `Application` otvorí `assets/embedded-data/main.pak` a skopíruje ho do interného aj do app-specific externého adresára súborov, ak sa tam ešte nenachádza platne veľký súbor. Tým sa odstráni potreba ručného kopírovania.

Vstupné APK má natívne knižnice iba pre `armeabi` (32-bit ARM). Tento workflow ich neprekladá na ARM64 ani nemení natívny renderer.

## Zatiaľ nevyriešené / čo treba otestovať

- Širokouhlé vykresľovanie: manifest sa zámerne nemení na resizable, pretože predchádzajúca taká úprava roztiahla obraz. Natívny pomer strán vyžaduje samostatný zásah a testovanie.
- Automatické načítanie `main.pak` je implementované pre interný a app-specific externý adresár; výsledný APK treba na zariadení otestovať. Ak konkrétny build hry očakáva inú cestu, tú treba potvrdiť logom z Androidu.
- Odstránenie sa týka vymenovaných SDK a ich mostíkov; neodstraňuje iné herné sieťové funkcie ani ďalšie platobné/reklamné integrácie, ktoré neboli v zadanom zozname (napríklad iné OEM platobné adaptéry).

Workflow kontroluje, že APK bolo znovu zostavené a podpis je platný. To samo osebe nie je náhrada za test spustenia hry na zariadení.
