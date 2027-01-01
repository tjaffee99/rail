"""Last touches to the English names of stations and lines (assemble.py): labels that OpenStreetMap or Wikidata give in
English but that are no name ("Construction" for Строительная, "Via Sacco and Vanzetti" in Novosibirsk), and untidy
writing ("№ 6", "Trg Slavija /Nemanjina/", "sp Zod"). station(en, native, cc) and line(en, native, ref, kind, cc) return the name."""
import re
# by native name (former Soviet countries)
CYR = {
    '10-а лінія': '10th Line', '50 лет СССР': '50-letiya SSSR', 'ул. 50 лет СССР': '50 Let SSSR', 'Агентство Аэрофлота': 'Agentstvo Aeroflota', 'Агенство воздушных сообщений': 'Agenstvo Vozdushnykh Soobshcheniy',
    'Вул. Амурська': 'Amurska Street', 'Вулиця 7-а Пересипська': '7th Peresypska Street', 'Авто отряд': 'Avtootryad', 'База': 'Baza', 'Баня': 'Banya', 'Керамическая': 'Keramicheskaya',
    'Екатерининский зал': 'Yekaterininsky Zal', 'Пров. Чехова': 'Chekhova Lane', 'Караульная': 'Karaulnaya', 'Строительная': 'Stroitelnaya', 'Стройиндустрия': 'Stroyindustriya', 'База Минстроя': 'Baza Minstroya',
    'Декабристы': 'Dekabristy', 'Диспетчерская': 'Dispetcherskaya', 'Восточная': 'Vostochnaya', 'Хозяйственная база': 'Khozyaystvennaya Baza', 'ул. Учебная': 'Uchebnaya Street', 'Электротехников': 'Elektrotekhnikov',
    'Электронно-вычислительная техника': 'Elektronno-Vychislitelnaya Tekhnika', 'Енергодільниця': 'Enerhodilnytsia', 'Экспресс': 'Ekspress', 'Геофизическая': 'Geofizicheskaya', 'Гусиный Брод': 'Gusiny Brod',
    'ул. Герцена': 'Herzen Street', 'Гостиница': 'Gostinitsa', 'Домостроителей': 'Domostroiteley', 'Горбатый путепровод': 'Gorbaty Overpass', 'Водородная': 'Vodorodnaya', 'Промкомзона': 'Promkomzona',
    'Ключевая': 'Klyuchevaya', 'Трикотажная фирма': 'Trikotazhnaya Firma', 'Усть-Мана': 'Ust-Mana', 'Медсанчасть': 'Medsanchast', 'Военкомат': 'Voyenkomat', 'Соловьиная роща': 'Solovyinaya Roshcha', 'Вузол': 'Vuzol',
    'Кошари Нові': 'Koshary Novi', 'Правая Обь': 'Pravaya Ob', 'По требованию': 'Request stop', 'по требованию': 'Request stop', 'Бюро пропусков': 'Byuro Propuskov', 'Пермь-Сортировочная': 'Perm-Sortirovochnaya',
    'Почтовая': 'Pochtovaya', 'Управление дороги': 'Upravleniye Dorogi', 'Красный Октябрь': 'Krasny Oktyabr', 'Вул. Червоноармійська': 'Chervonoarmiiska Street', 'Рославльское кольцо': 'Roslavlskoye Koltso',
    'Алое поле': 'Aloye Pole', 'Санэпидемстанция': 'Sanepidemstantsiya', 'Солнечная': 'Solnechnaya', 'Скоба': 'Skoba', 'Стальконструкция': 'Stalkonstruktsiya', 'Студенческая': 'Studencheskaya', 'Подстанция': 'Podstantsiya',
    'Приміський вокзал': 'Prymiskyi Vokzal', 'Вул. Чайковська': 'Chaikovska Street', 'Конечная ПРЗ': 'Terminus PRZ', 'Орловское кольцо': 'Orlovskoye Koltso', 'Стахановское кольцо': 'Stakhanovskoye Koltso',
    'Транспортное кольцо': 'Transportnoye Koltso', 'Кольцо Запсиба': 'Zapsib Loop', 'Городской сборный пункт': 'Gorodskoy Sborny Punkt', 'Ветеринарная станция': 'Veterinary Station', 'Улица Сакко и Ванцетти': 'Sacco and Vanzetti Street',
    'Юность': 'Yunost', 'Белый Яр': 'Bely Yar', 'Яузские Ворота': 'Yauzskiye Vorota', 'Юний технік': 'Yunyi Tekhnik', 'Полігон ТПВ': 'Polihon TPV', 'Лазурит': 'Lazurit', 'Новый путь': 'Novy Put',
    'Народный банк': 'Halyk Bank', 'Доменная печь №6': 'Domennaya Pech No. 6', 'Центральный переход': 'Tsentralny Perekhod', 'Южный переход': 'Yuzhny Perekhod', 'Каменный квартал': 'Kamenny Kvartal', 'Лакокраска': 'Lakokraska',
    'Первый Плановый посёлок': 'Pervy Planovy Posyolok', 'Строительный техникум': 'Construction College', 'жилой комплекс Дербышки': 'Derbyshki', 'имени М.П. Девятаева': 'Devyatayeva', 'Волга пост': 'Volga Post', 'Учугей': 'Uchugey',
    'Бассейн Дулкын': 'Dulkyn Pool', 'Унаха': 'Unakha', 'Київський райвиконком': 'Kyivskyi Raivykonkom', 'Шиликты': 'Shilikty', 'Станція Східна': 'Skhidna', 'Сіль': 'Sil', 'Кобыляцк': 'Kobylyatsk',
    'Монтажная улица': 'Montazhnaya Street', 'Река Волковка': 'Reka Volkovka', 'Рубежная дорога': 'Rubezhnaya Doroga', 'Торопецкая улица': 'Toropetskaya Street', 'Трамвайное депо': 'Tram Depot', 'Овощная база': 'Ovoshchnaya Baza',
    'Оптовая база': 'Optovaya Baza', 'Торговая база': 'Torgovaya Baza', 'Промбаза': 'Prombaza', 'База механизации': 'Baza Mekhanizatsii', 'Объединение Восток': 'Obyedineniye Vostok', 'Городские сады': 'Gorodskiye Sady', 'Ильинск-Сахалинский': 'Ilyinsk-Sakhalinsky',
}
EXACT = {('SAID BOUKHRISSA', 'DZ'): 'Said Boukhrissa', ('MOSTAFA BENBOULAID', 'DZ'): 'Mostafa Benboulaid', ('Lublin AIRPORT', 'PL'): 'Lublin Airport', ('SUBEDARGANJ', 'IN'): 'Subedarganj', ('PARKHAM', 'IN'): 'Parkham',
         ('NANHU', 'CN'): 'Nanhu', ('ZHOUJIAPO', 'CN'): 'Zhoujiapo', ('XINXIU Park', 'CN'): 'Xinxiu Park', ('sabz', 'IR'): 'Sabz', ('NishiKarashima chou', 'JP'): 'Nishi-Karashimachō', ('Yuinomori-central Station', 'JP'): 'Yuinomori-Chūō',
         ('Beijing Etrang Intrenational Exhibition & Convention Center', 'CN'): 'Beijing Etrong International Exhibition & Convention Center', ('CNIITMASH', 'RU'): 'TsNIITMASH', ('10-11', 'IN'): '10-11',
         ('Parco Nord - Istituto Tecniico (Cinisello Balsamo)', 'IT'): 'Parco Nord - Istituto Tecnico (Cinisello Balsamo)', ('Kirs', 'RU'): 'Kirs', ('YaGTU', 'RU'): 'YaGTU'}
def station(en, native, cc, kind='t'):
    n = en or ''
    if not n: return en
    if native in CYR and cc in ('RU', 'UA', 'BY', 'KZ', 'KG', 'UZ', 'MD', 'GE'): return CYR[native]
    if (n, cc) in EXACT: return EXACT[(n, cc)]
    n = re.sub(r'\s*\((?:request stop|on request|on demand)\)$|,? po trebovaniyu$', '', n, flags=re.I)
    n = re.sub(r'(?:№|\bNo\.?(?=\d)|#(?=\d))\s*(?=\d)', 'No. ', n)                # "School №14", "Depot No2"
    n = re.sub(r'\s+#$', '', n)
    if cc == 'AM': n = re.sub(r'^sp (?=[A-Z])', '', n)
    if cc == 'ES': n = n.replace(' | ', ' / ')
    if cc == 'RS': n = re.sub(r'^(.+?) /(.+)/$', r'\1 (\2)', n)
    if cc == 'US': n = n.replace(' | ', ' / ')
    if n.count('(') == n.count(')') + 1: n += ')'
    if re.search('[а-яіїє]', native or ''):
        n = re.sub(r'\b(SHCH|SH|CH|ZH|KH|TS|YU|YA|YE)(?=[a-z])', lambda m: m[1].title(), n)      # "SHkola"
        n = re.sub(r'^(?:im|imeni)\. (?=[A-Z])', '', n); n = re.sub(r"^«(.+)»$", r'\1', n).replace('«', '"').replace('»', '"')
        n = re.sub(r'\b(?:[Ss]tr|St)\.?$', 'Street', n) if re.search(r'(?i)\b(?:ул|вул)', native) else n
        n = re.sub(r'\b[Uu]l\.\s*,?\s*$', 'Street', n); n = re.sub(r'^[Uu]l\. (.+)$', r'\1 Street', n); n = re.sub(r'^[Vv]ul\. (.+)$', r'\1 Street', n); n = re.sub(r'^[Pp]r\. (.+)$', r'\1 Avenue', n)
        n = re.sub(r'^([a-z])', lambda m: m[1].upper(), n)
    n = re.sub(r'\bPl\.(?=[A-Z])', 'Pl. ', n); n = re.sub(r'\s*№$', '', n)
    if cc == 'UA' and kind != 'm':                     # "Vulytsia Kotsiubynskoho" and "Saperna Vulytsia" beside "Peremohy Street"
        for uk, e in (('Vulytsia', 'Street'), ('Ploshcha', 'Square'), ('Prospekt', 'Avenue'), ('Bulvar', 'Boulevard'), ('Provulok', 'Lane')):
            m = re.fullmatch(rf'(?:{uk} (.+)|(.+) {uk})', n)
            if m and not re.search(r'[,/(–]| - ', m[1] or m[2]): n = (m[1] or m[2]) + ' ' + e
    if cc == 'CN' and n.isupper() and len(n) > 5 and re.search('[\u4e00-\u9fff]', native or ''): n = 'Youyi South Road' if n == 'YOUYINANLU' else re.sub(r'\bLu$', 'Road', n.title())
    return n.strip()
LINES = {'Tram CHEONGJINSI GWEDOJEONCHA': 'Chongjin Tram', 'KARRUR SALEM': 'Karur – Salem', 'PTDOCK': 'Port Dock Line', 'COMILOG Mbinda – Mont Belo': 'COMILOG: Mbinda – Mont Belo', 'KISKUN IR': 'Kiskun IR', 'GEMENC IR': 'Gemenc IR',
         'IC GÖCSEJ': 'Göcsej IC', 'Kintetsu Limited Express AONIYOSHI': 'Kintetsu Limited Express Aoniyoshi', 'TOBU SKYTREE Line': 'Tobu Skytree Line', 'Tram GLNELG': 'Glenelg Tram', 'Tram FESTVL': 'Festival Centre Tram', 'Tram BTANIC': 'Botanic Gardens Tram',
         'Lublin AIRPORT – Lublin Główny': 'Lublin Airport – Lublin Główny', '"Golden Quadrilateral" Mumbai-Delhi railway': 'Mumbai – Delhi Railway', '(Tehran-)Parand-Hamedan Railway': 'Tehran – Parand – Hamedan Railway', '.italo': 'Italo',
         'da Aulla a La Spezia centrale Regionale': 'Aulla – La Spezia Centrale', '(Buxoro-)Proletarobod-Qashqadaryo(-Qarshi)': 'Buxoro – Qarshi', 'MTSD-1 "Belorussko-Savyolovskiy Diametr"': 'MCD-1 Belorussko-Savyolovsky Diameter',
         'MTSD-2 "Kursko-Rizhskiy Diametr"': 'MCD-2 Kursko-Rizhsky Diameter', 'MTSD-3 "Leningradsko-Kazanskiy Diametr"': 'MCD-3 Leningradsko-Kazansky Diameter', 'MTSD-4 "Kaluzhsko-Nizhegorodskiy Diametr"': 'MCD-4 Kaluzhsko-Nizhegorodsky Diameter',
         'SMUP "Beloe Ozero" Uzkokoleyka': 'Beloye Ozero Narrow-Gauge Railway', 'RB32 Rügensche BäderBahn "Rasender Roland“': 'RB32 Rasender Roland', 'Mizhnarodniy Train "Priieteniya"': 'International train "Prietenia"',
         'Ballygunge Junction-Budge Budge: Ballygunge Junction – Komagata Maru Budge Budge': 'Ballygunge Junction – Budge Budge'}
GREEK = str.maketrans('ΑΒΕΖΗΙΚΜΝΟΡΤΥΧΠ', 'ABEZHIKMNOPTYXP')
def line(en, native, ref, kind, cc):
    n = en or ''
    if not n: return en
    if n in LINES: return LINES[n]
    n = re.sub(r'(?:№|\bNo\.?(?=\d))\s*(?=\d)', 'No. ', n); n = re.sub(r'\bUl\. ([\w-]+)', r'\1 Street', n)
    if cc == 'GR': n = re.sub(r'^(Metro M|Tram T|Proastiakos P):', lambda m: m[1][:-1] + (ref or '').translate(GREEK).strip() + ':', n)
    if cc == 'UA': n = n.replace('М:', 'M:'); n = re.sub(r'^Firmovyi Train (?=")', 'Train ', n); n = re.sub(r'^Mizhnarodn[iy]+ Train (?=")', 'International train ', n)
    if kind == 't' and cc in ('UA', 'RU', 'BY', 'KZ'): n = re.sub(r'^(Tram [\w/]+) ?\(.*[-–—].*\)$', r'\1', n)          # Tram 22 (one terminus-the other)
    if cc == 'PL': n = n.replace('Fieldorfa"Nila" - Silwana', 'Fieldorfa "Nila" / Silwana')
    if cc == 'US': n = re.sub(r'^NYCS [-–] (?:S (?=.*Shuttle))?', '', n)
    if cc == 'IT': n = re.sub(r'^\((?:RV|R)\) ', '', n)
    n = re.sub(r'^[Rr]ailway (?=[A-Z])', '', n); n = re.sub(r'^tram (?=\d)', 'Tram ', n)
    if kind == 't' and re.fullmatch(r'[A-Z]?\d{0,3}[A-Z]?/?', n) and n == (ref or n): n = 'Tram ' + n      # "59A", "B"
    return n.strip()
