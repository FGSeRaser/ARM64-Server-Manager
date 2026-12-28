// ARM64 Server Manager
//
// Konvention für Images (tar.gz / tgz / tar):
//   Im Archiv-Root muss eine Datei "start.sh" liegen. Die App startet sie mit
//   /system/bin/sh im entpackten Image-Ordner. Beispiel:
//
//     #!/system/bin/sh
//     cd "$(dirname "$0")/bedrock"
//     export BOX64_LD_LIBRARY_PATH="$PWD/lib64"
//     exec ../box64/box64 ./bedrock_server
//
//   "exec" ist wichtig, damit "Stop" den Server wirklich erreicht.
//
// pubspec.yaml -> dependencies:
//   file_picker: ^13.1.0
//   path_provider: ^2.1.0
//   flutter_foreground_task: ^8.0.0
//
// AndroidManifest.xml (außerhalb von <application>):
//   <uses-permission android:name="android.permission.INTERNET"/>
//   <uses-permission android:name="android.permission.FOREGROUND_SERVICE"/>
//   <uses-permission android:name="android.permission.WAKE_LOCK"/>
//   <uses-permission android:name="android.permission.POST_NOTIFICATIONS"/>
//   <uses-permission android:name="android.permission.REQUEST_IGNORE_BATTERY_OPTIMIZATIONS"/>
//   (den <service>-Eintrag bringt das Plugin selbst mit)
//
// android/app/build.gradle: targetSdkVersion 28
//   (ab Android 10 darf eine App mit targetSdk >= 29 keine Dateien aus ihrem
//    Datenordner ausführen)

import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';
import 'package:flutter_foreground_task/flutter_foreground_task.dart';
import 'package:open_filex/open_filex.dart';
import 'package:path_provider/path_provider.dart';

void main() => runApp(const ServerManagerApp());

const _bg = Color(0xFF1E1E2E);
const _surface = Color(0xFF313244);
const _surfaceDark = Color(0xFF181825);
const _console = Color(0xFF11111B);
const _border = Color(0xFF45475A);
const _green = Color(0xFFA6E3A1);
const _blue = Color(0xFF89B4FA);
const _orange = Color(0xFFFAB387);
const _red = Color(0xFFF38BA8);
const _grey = Color(0xFF9399B2);

/// Muss zur Release-Nummer passen (der Release-Workflow prüft das).
const appVersion = '1.3.0';
const _repo = 'FGSeRaser/ARM64-Server-Manager';

/// "v1.10.2" > "v1.9.9"
bool isNewer(String remote, String local) {
  List<int> parts(String v) =>
      v.replaceAll(RegExp(r'^[vV]'), '').split(RegExp(r'[.+-]')).take(3).map((e) => int.tryParse(e) ?? 0).toList();
  final r = parts(remote), l = parts(local);
  for (var i = 0; i < 3; i++) {
    final a = i < r.length ? r[i] : 0, b = i < l.length ? l[i] : 0;
    if (a != b) return a > b;
  }
  return false;
}

/// Fertige Images zur Schnellwahl beim Hinzufügen (liegen im Release v1.0.0)
const _imgBase = 'https://github.com/FGSeRaser/ARM64-Server-Manager/releases/download/v1.0.0';
const _presetImages = [
  ('🟩', 'Minecraft Bedrock', '$_imgBase/bedrock-full.tar.gz'),
  ('☕', 'Minecraft Java + Bedrock', '$_imgBase/paper-full.tar.gz'),
  ('🤖', 'Discord-Bots', '$_imgBase/bots-full.tar.gz'),
];

const _defaultBedrockUrl =
    'https://github.com/FGSeRaser/ARM64-Server-Manager/releases/download/v1.0.0/bedrock-full.tar.gz';

class ServerManagerApp extends StatelessWidget {
  const ServerManagerApp({super.key});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'ARM64 Server Manager',
      debugShowCheckedModeBanner: false,
      theme: ThemeData.dark().copyWith(
        scaffoldBackgroundColor: _bg,
        cardColor: _surface,
        primaryColor: _blue,
      ),
      home: const DashboardScreen(),
    );
  }
}

/// Ein Eintrag in der Image-Liste.
class ServerImage {
  String id;
  String name;
  String sourceType; // 'url' oder 'local'
  String source; // URL oder lokaler Dateipfad
  bool installed;

  ServerImage({
    required this.id,
    required this.name,
    required this.sourceType,
    required this.source,
    this.installed = false,
  });

  Map<String, dynamic> toJson() => {
        'id': id,
        'name': name,
        'sourceType': sourceType,
        'source': source,
        'installed': installed,
      };

  factory ServerImage.fromJson(Map<String, dynamic> j) => ServerImage(
        id: j['id'] as String,
        name: j['name'] as String? ?? 'Server',
        sourceType: j['sourceType'] as String? ?? 'url',
        source: j['source'] as String? ?? '',
        installed: j['installed'] as bool? ?? false,
      );
}

class DashboardScreen extends StatefulWidget {
  const DashboardScreen({super.key});

  @override
  State<DashboardScreen> createState() => _DashboardScreenState();
}

class _DashboardScreenState extends State<DashboardScreen> {
  bool isDe = true;

  /// Vom Nutzer gewählter Backup-Ordner (null = Download/ARM64-Server-Manager)
  String? backupDir;
  bool ready = false;
  int tab = 0;

  late Directory baseDir;
  final List<ServerImage> images = [];

  /// Laufende Prozesse (Image-ID -> Prozess)
  final Map<String, Process> running = {};

  /// Laufende Discord-Bots ("<Image-ID>/<Bot-ID>" -> Prozess)
  final Map<String, Process> botProcs = {};

  /// Bots, die beim App-Start automatisch starten ("<Image-ID>/<Bot-ID>")
  final Set<String> autostartBots = {};

  /// Bot-Katalog von GitHub (null = noch nicht geladen)
  List<Map<String, dynamic>>? botCatalog;

  /// Beschäftigte Images (Image-ID -> Fortschritt 0..1, null = unbestimmt)
  final Map<String, double?> busy = {};

  /// Aktionen aus actions.json des Images (Image-ID -> [{label, cmd}])
  final Map<String, List<Map<String, String>>> actions = {};

  /// Images, für die gerade eine Aktion läuft
  final Set<String> taskBusy = {};

  /// Gefundenes Update: {tag, notes, apk}
  Map<String, String>? update;
  double? updateProgress;
  bool updateChecking = false;

  /// Mitlesen der Server-Ausgabe (für den Einrichtungs-Assistenten)
  final Map<String, void Function(String)> lineHooks = {};

  /// Images, bei denen der Einrichtungs-Assistent gerade läuft (Text = aktueller Schritt)
  final Map<String, String> wizard = {};

  final List<String> logLines = [];
  final ScrollController logScroll = ScrollController();
  final TextEditingController cmdController = TextEditingController();
  String? consoleTarget;
  String shellCwd = '';

  String tr(String de, String en) => isDe ? de : en;

  void refresh() {
    if (mounted) setState(() {});
  }

  @override
  void initState() {
    super.initState();
    init();
  }

  @override
  void dispose() {
    // Laufende Server werden bewusst NICHT beendet: der Foreground-Service
    // hält den App-Prozess am Leben.
    logScroll.dispose();
    cmdController.dispose();
    super.dispose();
  }

  // --------------------------------------------------- Foreground-Service

  bool permsAsked = false;

  /// Meldung vom Datei-Auswählen (wird im Dialog angezeigt)
  String pickMessage = '';

  void initForegroundTask() {
    FlutterForegroundTask.init(
      androidNotificationOptions: AndroidNotificationOptions(
        channelId: 'server_manager_running',
        channelName: 'Server Manager',
        channelDescription: 'Hält die Server im Hintergrund am Laufen',
        channelImportance: NotificationChannelImportance.LOW,
        priority: NotificationPriority.LOW,
      ),
      iosNotificationOptions: const IOSNotificationOptions(),
      foregroundTaskOptions: ForegroundTaskOptions(
        eventAction: ForegroundTaskEventAction.nothing(),
        autoRunOnBoot: false,
        allowWakeLock: true,
        allowWifiLock: true,
      ),
    );
  }

  /// Einmalig: Benachrichtigung erlauben + Akku-Optimierung abschalten,
  /// sonst killt Android den Server nach einer Weile.
  Future<void> requestBackgroundPermissions() async {
    if (permsAsked) return;
    permsAsked = true;
    try {
      final notif = await FlutterForegroundTask.checkNotificationPermission();
      if (notif != NotificationPermission.granted) {
        await FlutterForegroundTask.requestNotificationPermission();
      }
      if (!await FlutterForegroundTask.isIgnoringBatteryOptimizations) {
        await FlutterForegroundTask.requestIgnoreBatteryOptimization();
      }
    } catch (e) {
      log('⚠️ ${tr('Berechtigungen', 'Permissions')}: $e');
    }
  }

  /// Service läuft genau dann, wenn mindestens ein Server läuft.
  Future<void> syncService() async {
    try {
      final active = await FlutterForegroundTask.isRunningService;
      if (running.isEmpty && botProcs.isEmpty) {
        if (active) await FlutterForegroundTask.stopService();
        return;
      }
      final names = [
        ...running.keys.map((id) => byId(id)?.name ?? id),
        ...botProcs.keys.map((k) => '🤖 ${botName(k)}'),
      ].join(', ');
      final text = '${tr('Läuft', 'Running')}: $names';
      if (active) {
        await FlutterForegroundTask.updateService(
          notificationTitle: 'ARM64 Server Manager',
          notificationText: text,
        );
      } else {
        await FlutterForegroundTask.startService(
          serviceId: 256,
          notificationTitle: 'ARM64 Server Manager',
          notificationText: text,
        );
      }
    } catch (e) {
      log('⚠️ Foreground-Service: $e');
    }
  }

  // ---------------------------------------------------------------- Setup

  Future<void> init() async {
    initForegroundTask();
    baseDir = await getApplicationDocumentsDirectory();
    final cfg = File('${baseDir.path}/config.json');
    if (await cfg.exists()) {
      try {
        final data = jsonDecode(await cfg.readAsString()) as Map<String, dynamic>;
        isDe = data['isDe'] as bool? ?? true;
        backupDir = data['backupDir'] as String?;
        autostartBots.addAll(((data['autostartBots'] as List?) ?? const []).map((e) => e.toString()));
        for (final e in (data['images'] as List? ?? [])) {
          images.add(ServerImage.fromJson(e as Map<String, dynamic>));
        }
      } catch (_) {
        // kaputte Config ignorieren
      }
    }
    if (images.isEmpty) {
      images.add(ServerImage(
        id: 'bedrock',
        name: 'Minecraft Bedrock',
        sourceType: 'url',
        source: _defaultBedrockUrl,
      ));
    }
    for (final img in images) {
      img.installed = img.installed && Directory(serverPath(img)).existsSync();
      if (img.installed) loadActions(img);
    }
    ready = true;
    checkForUpdate();
    startAutostartBots();
    log(tr('Bereit. Installiere ein Image und starte es mit einem Klick.',
        'Ready. Install an image and start it with one tap.'));
    refresh();
  }

  String serverPath(ServerImage img) => '${baseDir.path}/servers/${img.id}';

  Future<void> saveConfig() async {
    try {
      await File('${baseDir.path}/config.json').writeAsString(jsonEncode({
        'isDe': isDe,
        if (backupDir != null) 'backupDir': backupDir,
        'autostartBots': autostartBots.toList(),
        'images': images.map((e) => e.toJson()).toList(),
      }));
    } catch (e) {
      log('⚠️ Config konnte nicht gespeichert werden: $e');
    }
  }

  ServerImage? byId(String? id) {
    if (id == null) return null;
    for (final i in images) {
      if (i.id == id) return i;
    }
    return null;
  }

  void log(String text) {
    if (!mounted) return;
    setState(() {
      logLines.addAll(text.split('\n'));
      if (logLines.length > 2000) {
        logLines.removeRange(0, logLines.length - 2000);
      }
    });
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (logScroll.hasClients) {
        logScroll.jumpTo(logScroll.position.maxScrollExtent);
      }
    });
  }

  // ---------------------------------------------------------- Datei wählen

  Future<String?> pickArchive() async {
    try {
      pickMessage = '';
      // file_picker >= 12: statischer Aufruf, liefert eine einzelne PlatformFile
      final PlatformFile? file = await FilePicker.pickFile(type: FileType.any);
      if (file == null) return null;

      final name = file.name;
      final pickedPath = file.path; // kann null sein, dann wird gestreamt
      final lower = name.toLowerCase();
      if (!(lower.endsWith('.tar.gz') || lower.endsWith('.tgz') || lower.endsWith('.tar'))) {
        pickMessage = tr('⚠️ „$name“ ist keine .tar.gz, .tgz oder .tar Datei.',
            '⚠️ "$name" is not a .tar.gz, .tgz or .tar file.');
        log(pickMessage);
        return null;
      }

      // Datei dauerhaft in den App-Speicher kopieren.
      log(tr('📂 Kopiere Datei in den App-Speicher…', '📂 Copying file into app storage…'));
      final dir = Directory('${baseDir.path}/images');
      await dir.create(recursive: true);
      final dest = '${dir.path}/${DateTime.now().millisecondsSinceEpoch}_$name';
      if (pickedPath != null && File(pickedPath).existsSync()) {
        // Direkter Dateipfad: nativ kopieren (kein RAM nötig)
        await File(pickedPath).copy(dest);
        // Nur temporäre Kopien im Cache löschen, nie die Originaldatei des Nutzers
        if (pickedPath.contains('/cache/')) {
          try {
            await File(pickedPath).delete();
          } catch (_) {}
        }
      } else {
        // Kein Pfad (z. B. content://): in Stücken streamen
        final sink = File(dest).openWrite();
        try {
          await sink.addStream(file.readAsByteStream());
        } finally {
          await sink.close();
        }
      }
      final size = File(dest).existsSync() ? File(dest).lengthSync() : 0;
      if (size == 0) {
        pickMessage = tr('❌ Die Datei konnte nicht kopiert werden (0 Bytes).',
            '❌ The file could not be copied (0 bytes).');
        log(pickMessage);
        return null;
      }
      log('✅ ${tr('Datei übernommen', 'File imported')}: $name (${(size / 1048576).toStringAsFixed(1)} MB)');
      return dest;
    } catch (e) {
      pickMessage = '❌ ${tr('Fehler beim Datei-Picker', 'File picker error')}: $e';
      log(pickMessage);
      return null;
    }
  }

  Future<void> deleteManagedArchive(String path) async {
    if (path.startsWith('${baseDir.path}/images/')) {
      try {
        await File(path).delete();
      } catch (_) {}
    }
  }

  // ------------------------------------------------------------ Installation

  Future<void> download(ServerImage img, String target) async {
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 20);
    try {
      final req = await client.getUrl(Uri.parse(img.source));
      req.followRedirects = true;
      req.maxRedirects = 8;
      final resp = await req.close();
      if (resp.statusCode != 200) {
        throw HttpException('HTTP ${resp.statusCode}');
      }
      final total = resp.contentLength;
      final sink = File(target).openWrite();
      var received = 0;
      var lastPct = -1;
      try {
        await for (final chunk in resp) {
          sink.add(chunk);
          received += chunk.length;
          if (total > 0) {
            final pct = received * 100 ~/ total;
            if (pct != lastPct) {
              lastPct = pct;
              busy[img.id] = received / total;
              refresh();
            }
          }
        }
      } finally {
        await sink.close();
      }
      log('✅ ${tr('Download fertig', 'Download finished')} (${(received / 1048576).toStringAsFixed(1)} MB)');
    } finally {
      client.close();
    }
  }

  /// Entpackt mit dem System-tar von Android (behält Symlinks & Rechte,
  /// braucht kaum RAM – wichtig bei großen Images).
  Future<bool> extractArchive(String archive, String target) async {
    final flag = archive.toLowerCase().endsWith('.tar') ? '-xf' : '-xzf';
    for (final exe in ['/system/bin/tar', 'tar']) {
      try {
        final r = await Process.run(exe, [flag, archive, '-C', target]);
        final err = '${r.stderr}'.trim();
        if (err.isNotEmpty) {
          log(err.length > 1500 ? '${err.substring(0, 1500)}…' : err);
        }
        return r.exitCode == 0;
      } on ProcessException {
        continue;
      }
    }
    log('❌ ${tr('Kein tar auf diesem Gerät gefunden.', 'No tar found on this device.')}');
    return false;
  }

  Future<void> install(ServerImage img) async {
    if (busy.containsKey(img.id) || running.containsKey(img.id)) return;
    busy[img.id] = null;
    refresh();
    log('🚀 ${tr('Installiere', 'Installing')} ${img.name}…');

    String? tempArchive;
    try {
      String archivePath;
      if (img.sourceType == 'local') {
        if (!File(img.source).existsSync()) {
          log('❌ ${tr('Lokale Datei nicht gefunden. Bitte Quelle neu wählen.', 'Local file not found. Please choose the source again.')}');
          return;
        }
        archivePath = img.source;
      } else {
        if (!img.source.startsWith('http')) {
          log('❌ ${tr('Ungültige URL.', 'Invalid URL.')}');
          return;
        }
        log('🌐 ${tr('Lade herunter', 'Downloading')}:\n${img.source}');
        tempArchive = '${baseDir.path}/tmp_${img.id}.tar.gz';
        await download(img, tempArchive);
        archivePath = tempArchive;
      }

      // Bestehende Daten (z. B. Welten) bleiben erhalten: es wird nur drübergeschrieben.
      final dir = Directory(serverPath(img));
      await dir.create(recursive: true);

      busy[img.id] = null;
      refresh();
      log('📦 ${tr('Entpacke… (kann dauern)', 'Extracting… (may take a while)')}');
      final ok = await extractArchive(archivePath, dir.path);

      final startSh = File('${dir.path}/start.sh');
      if (startSh.existsSync()) {
        try {
          await Process.run('/system/bin/chmod', ['755', startSh.path]);
        } catch (_) {}
      }

      if (!ok && !startSh.existsSync()) {
        log('❌ ${tr('Entpacken fehlgeschlagen.', 'Extraction failed.')}');
        return;
      }
      if (!ok) {
        log('⚠️ ${tr('Entpacken mit Warnungen beendet (siehe oben).', 'Extraction finished with warnings (see above).')}');
      }
      if (!startSh.existsSync()) {
        log('⚠️ ${tr('Im Image fehlt start.sh – ohne diese Datei kann der Server nicht gestartet werden.', 'The image has no start.sh – the server cannot be started without it.')}');
      }

      img.installed = true;
      loadActions(img);
      await saveConfig();
      log('🎉 ${tr('Installation abgeschlossen', 'Installation complete')}:\n${dir.path}');
    } catch (e) {
      log('❌ ${tr('Fehler bei der Installation', 'Installation error')}:\n$e');
    } finally {
      if (tempArchive != null) {
        try {
          await File(tempArchive).delete();
        } catch (_) {}
      }
      busy.remove(img.id);
      refresh();
    }
  }

  Future<void> uninstall(ServerImage img) async {
    if (running.containsKey(img.id) || busy.containsKey(img.id)) return;
    busy[img.id] = null;
    refresh();
    try {
      final dir = Directory(serverPath(img));
      if (await dir.exists()) await dir.delete(recursive: true);
      img.installed = false;
      actions.remove(img.id);
      await saveConfig();
      log('🗑️ ${img.name} ${tr('deinstalliert.', 'uninstalled.')}');
    } catch (e) {
      log('❌ $e');
    } finally {
      busy.remove(img.id);
      refresh();
    }
  }

  // --------------------------------------------------------- Start / Stop

  Future<void> startServer(ServerImage img) async {
    if (running.containsKey(img.id) || busy.containsKey(img.id)) return;
    final dir = serverPath(img);
    if (!File('$dir/start.sh').existsSync()) {
      log('❌ ${tr('start.sh fehlt im Image-Ordner.', 'start.sh is missing in the image folder.')}');
      return;
    }
    try {
      await requestBackgroundPermissions();
      await Directory('$dir/tmp').create(recursive: true);
      log('▶️ ${tr('Starte', 'Starting')} ${img.name}…');
      final p = await Process.start(
        '/system/bin/sh',
        ['start.sh'],
        workingDirectory: dir,
        environment: {'HOME': dir, 'TMPDIR': '$dir/tmp', 'SERVER_DIR': dir, 'APP_LANG': isDe ? 'de' : 'en'},
      );
      p.stdin.done.catchError((_) {});
      running[img.id] = p;
      consoleTarget ??= img.id;
      refresh();
      await syncService();

      final prefix = images.length > 1 ? '[${img.name}] ' : '';
      const dec = Utf8Decoder(allowMalformed: true);
      p.stdout
          .transform(dec)
          .transform(const LineSplitter())
          .listen((l) {
            log('$prefix$l');
            lineHooks[img.id]?.call(l);
          });
      p.stderr
          .transform(dec)
          .transform(const LineSplitter())
          .listen((l) {
            log('$prefix$l');
            lineHooks[img.id]?.call(l);
          });
      p.exitCode.then((code) {
        running.remove(img.id);
        log('⏹️ ${img.name} ${tr('beendet', 'exited')} (Exit $code)');
        refresh();
        syncService();
      });
    } catch (e) {
      log('❌ ${tr('Start fehlgeschlagen', 'Start failed')}: $e');
    }
  }

  void stopServer(ServerImage img) {
    final p = running[img.id];
    if (p == null) return;
    log('⏹️ ${tr('Sende "stop"…', 'Sending "stop"…')}');
    try {
      p.stdin.writeln('stop');
    } catch (_) {}
    Future.delayed(const Duration(seconds: 20), () {
      if (running[img.id] == p) {
        p.kill(ProcessSignal.sigkill);
        log('⚠️ ${tr('Server reagiert nicht – beendet erzwungen.', 'Server not responding – killed.')}');
      }
    });
  }

  void killServer(ServerImage img) {
    final p = running[img.id];
    if (p == null) return;
    p.kill(ProcessSignal.sigkill);
    log('☠️ ${img.name} ${tr('hart beendet.', 'killed.')}');
  }

  // --------------------------------------------------------------- Konsole

  /// Liest actions.json aus dem Image-Ordner, Format:
  /// [{"label": "Backup", "cmd": "sh backup.sh"}]
  void loadActions(ServerImage img) {
    final list = <Map<String, String>>[];
    try {
      final f = File('${serverPath(img)}/actions.json');
      if (f.existsSync()) {
        for (final e in jsonDecode(f.readAsStringSync()) as List) {
          final m = e as Map;
          final l = m['label'];
          final c = m['cmd'];
          final pr = m['prompt'];
          final ex = m['export'];
          final ed = m['edit'];
          if (l is String && (c is String || ed is String)) {
            list.add({
              'label': l,
              if (c is String) 'cmd': c,
              if (pr is String) 'prompt': pr,
              if (ex is String) 'export': ex,
              if (ed is String) 'edit': ed,
            });
          }
        }
      }
    } catch (_) {
      // kaputte actions.json ignorieren
    }
    actions[img.id] = list;
  }

  /// Kopiert neue Dateien aus <Image-Ordner>/<rel> in einen Ordner, den der
  /// Nutzer leicht erreicht: erst Download/ARM64-Server-Manager/<id>, sonst
  /// der App-Ordner auf dem Speicher (Android/data/<Paket>/files/backups/<id>).
  Future<void> exportFiles(ServerImage img, String rel) async {
    final src = Directory('${serverPath(img)}/$rel');
    if (!src.existsSync()) {
      log('⚠️ ${tr('Kein Ordner zum Exportieren gefunden', 'No folder to export found')}: $rel');
      return;
    }
    final files = src.listSync().whereType<File>().toList();
    if (files.isEmpty) return;

    final candidates = <String>[
      if (backupDir != null) '$backupDir/${img.id}',
      '/storage/emulated/0/Download/ARM64-Server-Manager/${img.id}',
    ];
    try {
      final ext = await getExternalStorageDirectory();
      if (ext != null) candidates.add('${ext.path}/backups/${img.id}');
    } catch (_) {}

    for (final path in candidates) {
      try {
        final dest = Directory(path);
        await dest.create(recursive: true);
        var copied = 0;
        for (final f in files) {
          final name = f.uri.pathSegments.last;
          final target = File('$path/$name');
          if (target.existsSync() && target.lengthSync() == f.lengthSync()) continue;
          await f.copy(target.path);
          copied++;
        }
        log('📁 ${tr('Backup exportiert nach', 'Backup exported to')}: $path ($copied ${tr('neu', 'new')})');
        if (backupDir != null && !path.startsWith(backupDir!)) {
          log('⚠️ ${tr('In den gewählten Ordner konnte nicht geschrieben werden – stattdessen hier gespeichert.', 'Could not write to the chosen folder – saved here instead.')}');
        }
        if (!path.contains('/Download/') && !(backupDir != null && path.startsWith(backupDir!))) {
          log('ℹ️ ${tr(
            'Zugriff auf den Download-Ordner fehlt. Erlaube der App unter Einstellungen → Apps → ARM64 Server Manager → Berechtigungen den Zugriff auf Dateien/Speicher, dann nochmal Backup. Bis dahin findest du die Dateien per USB-Kabel am PC unter Android/data/…/files/backups.',
            'No access to the Download folder. Allow storage/files access for the app under Settings → Apps → ARM64 Server Manager → Permissions, then run Backup again. Until then you can find the files via USB cable on a PC under Android/data/…/files/backups.')}');
        }
        return;
      } catch (_) {
        continue;
      }
    }
    log('❌ ${tr('Export fehlgeschlagen. Die Backups liegen weiter im Image-Ordner:', 'Export failed. The backups remain in the image folder:')} ${src.path}');
  }

  /// Führt einen Befehl im Ubuntu des Images aus (über das vorhandene run.sh).
  /// So braucht die App-Funktion kein neues Image. Gibt den Exit-Code zurück.
  Future<int> runInImage(ServerImage img, List<String> args,
      {void Function(String)? onOut}) async {
    final dir = serverPath(img);
    await Directory('$dir/tmp').create(recursive: true);
    final p = await Process.start(
      '/system/bin/sh',
      ['run.sh', ...args],
      workingDirectory: dir,
      environment: {
        'HOME': dir,
        'TMPDIR': '$dir/tmp',
        'SERVER_DIR': dir,
        'APP_LANG': isDe ? 'de' : 'en',
      },
    );
    p.stdin.done.catchError((_) {});
    const dec = Utf8Decoder(allowMalformed: true);
    final outF = p.stdout.transform(dec).transform(const LineSplitter()).forEach(onOut ?? log);
    final errF = p.stderr.transform(dec).transform(const LineSplitter()).forEach(log);
    final code = await p.exitCode;
    await Future.wait([outF, errF]);
    return code;
  }

  /// Spielt ein Backup (.tar.gz) wieder ein, z. B. auf einem neuen Handy.
  /// Standard: nur die Welt. Die bisherige Welt wird nicht gelöscht, sondern
  /// nach before_restore_<Zeit> im Serverordner verschoben.
  Future<void> restoreBackup(ServerImage img) async {
    if (taskBusy.contains(img.id) || busy.containsKey(img.id)) return;
    if (running.containsKey(img.id)) {
      log(tr('⚠️ Bitte zuerst den Server stoppen.', '⚠️ Please stop the server first.'));
      return;
    }
    final rootfs = '${serverPath(img)}/rootfs';
    final tmpArchive = '$rootfs/root/restore.tar.gz';
    taskBusy.add(img.id);
    refresh();
    try {
      final PlatformFile? file = await FilePicker.pickFile(type: FileType.any);
      if (file == null) {
        log(tr('Abgebrochen (keine Datei gewählt).', 'Cancelled (no file chosen).'));
        return;
      }
      final lower = file.name.toLowerCase();
      if (!(lower.endsWith('.tar.gz') || lower.endsWith('.tgz'))) {
        log(tr('⚠️ „${file.name}“ ist kein Backup (.tar.gz).', '⚠️ "${file.name}" is not a backup (.tar.gz).'));
        return;
      }
      log(tr('📂 Lese Backup…', '📂 Reading backup…'));
      await Directory('$rootfs/root').create(recursive: true);
      final pickedPath = file.path;
      if (pickedPath != null && File(pickedPath).existsSync()) {
        await File(pickedPath).copy(tmpArchive);
        if (pickedPath.contains('/cache/')) {
          try {
            await File(pickedPath).delete();
          } catch (_) {}
        }
      } else {
        final sink = File(tmpArchive).openWrite();
        try {
          await sink.addStream(file.readAsByteStream());
        } finally {
          await sink.close();
        }
      }

      // Inhalt des Backups prüfen
      final listing = <String>[];
      final lc = await runInImage(img, ['tar', '-tzf', '/root/restore.tar.gz'],
          onOut: listing.add);
      final names = listing
          .map((l) => l.startsWith('./') ? l.substring(2) : l)
          .where((l) => l.isNotEmpty)
          .toList();
      if (lc != 0 || names.isEmpty) {
        log(tr('❌ Das ist kein gültiges Backup.', '❌ This is not a valid backup.'));
        return;
      }
      bool has(String item) =>
          names.any((n) => n == item || n.startsWith('$item/'));
      final bedrockBackup = has('worlds');
      final paperBackup = has('world');
      if (!bedrockBackup && !paperBackup) {
        log(tr('❌ Im Backup wurde keine Welt gefunden (erwartet: „worlds“ oder „world“).',
            '❌ No world found in the backup (expected "worlds" or "world").'));
        return;
      }
      final isPaperImage = File('$rootfs/usr/local/bin/Paper-Run').existsSync();
      final isBedrockImage = File('$rootfs/usr/local/bin/Minecraft-Run').existsSync();
      if ((bedrockBackup && isPaperImage) || (!bedrockBackup && isBedrockImage)) {
        log(tr('❌ Dieses Backup gehört zu einem anderen Server-Typ (Bedrock ↔ Paper). Bitte im passenden Image einspielen.',
            '❌ This backup belongs to a different server type (Bedrock ↔ Paper). Please restore it in the matching image.'));
        return;
      }
      final targetName = bedrockBackup ? 'minecraft-server' : 'paper-server';
      final worldItems = bedrockBackup
          ? <String>['worlds']
          : ['world', 'world_nether', 'world_the_end'].where(has).toList();
      final allItems = bedrockBackup
          ? worldItems
          : [
              'world', 'world_nether', 'world_the_end', 'server.properties',
              'ops.json', 'whitelist.json', 'launcher.properties',
              'plugins/Geyser-Spigot', 'plugins/floodgate',
            ].where(has).toList();
      final extras = allItems.length > worldItems.length;

      if (!mounted) return;
      final choice = await showDialog<String>(
        context: context,
        builder: (ctx) => AlertDialog(
          title: Text(tr('Backup einspielen', 'Restore backup')),
          content: Text(tr(
            'Backup: ${file.name}\n\nDie aktuelle Welt wird nicht gelöscht, sondern in den Ordner „before_restore_…“ im Serverordner verschoben.',
            'Backup: ${file.name}\n\nThe current world is not deleted but moved into a "before_restore_…" folder inside the server folder.',
          )),
          actions: [
            TextButton(onPressed: () => Navigator.pop(ctx), child: Text(tr('Abbrechen', 'Cancel'))),
            if (extras)
              TextButton(
                  onPressed: () => Navigator.pop(ctx, 'all'),
                  child: Text(tr('Welt + Einstellungen', 'World + settings'))),
            TextButton(
                onPressed: () => Navigator.pop(ctx, 'world'),
                child: Text(tr('Nur Welt', 'World only'))),
          ],
        ),
      );
      if (choice == null) {
        log(tr('Abgebrochen.', 'Cancelled.'));
        return;
      }
      final items = choice == 'all' ? allItems : worldItems;

      final targetDir = '$rootfs/root/$targetName';
      await Directory(targetDir).create(recursive: true);
      final ts = DateTime.now().millisecondsSinceEpoch;
      final before = '$targetDir/before_restore_$ts';
      final moved = <String>[];
      Future<void> move(String from, String to) async {
        await Directory(File(to).parent.path).create(recursive: true);
        if (FileSystemEntity.isDirectorySync(from)) {
          await Directory(from).rename(to);
        } else {
          await File(from).rename(to);
        }
      }

      for (final it in items) {
        final path = '$targetDir/$it';
        if (FileSystemEntity.typeSync(path, followLinks: false) ==
            FileSystemEntityType.notFound) continue;
        await move(path, '$before/$it');
        moved.add(it);
      }
      if (moved.isNotEmpty) {
        log(tr('📦 Bisherige Daten gesichert in: root/$targetName/before_restore_$ts',
            '📦 Previous data kept in: root/$targetName/before_restore_$ts'));
      }

      log(tr('⏳ Spiele Backup ein (das kann etwas dauern)…', '⏳ Restoring backup (this can take a while)…'));
      final code = await runInImage(
          img, ['tar', '-xzf', '/root/restore.tar.gz', '-C', '/root/$targetName', ...items]);
      if (code != 0) {
        log(tr('❌ Einspielen fehlgeschlagen, stelle den alten Stand wieder her…',
            '❌ Restore failed, putting the previous state back…'));
        for (final it in items) {
          final path = '$targetDir/$it';
          try {
            if (FileSystemEntity.isDirectorySync(path)) {
              await Directory(path).delete(recursive: true);
            } else if (File(path).existsSync()) {
              await File(path).delete();
            }
          } catch (_) {}
          if (moved.contains(it)) {
            try {
              await move('$before/$it', path);
            } catch (e) {
              log('⚠️ $it: $e');
            }
          }
        }
        return;
      }
      log(tr('✅ Backup eingespielt. Du kannst den Server jetzt starten.',
          '✅ Backup restored. You can start the server now.'));
      if (bedrockBackup) {
        try {
          final names2 = Directory('$targetDir/worlds')
              .listSync()
              .whereType<Directory>()
              .map((d) => d.uri.pathSegments.where((s) => s.isNotEmpty).last)
              .toList();
          if (names2.isNotEmpty) {
            log(tr(
              'ℹ️ Welt-Ordner im Backup: ${names2.join(', ')}. Falls abweichend, trage genau diesen Namen unter „Einstellungen“ bei level-name ein, sonst legt der Server eine neue Welt an.',
              'ℹ️ World folder in the backup: ${names2.join(', ')}. If different, set exactly this name as level-name under "Settings", otherwise the server creates a new world.'));
          }
        } catch (_) {}
      }
    } catch (e) {
      log('❌ ${tr('Einspielen', 'Restore')}: $e');
    } finally {
      try {
        final f = File(tmpArchive);
        if (f.existsSync()) await f.delete();
      } catch (_) {}
      taskBusy.remove(img.id);
      refresh();
    }
  }

  /// Öffnet einen Editor für eine Einstellungsdatei (z. B. server.properties).
  Future<void> openEditor(ServerImage img, String label, String rel) async {
    final path = '${serverPath(img)}/$rel';
    if (!File(path).existsSync()) {
      log('⚠️ ${tr('Die Datei gibt es noch nicht. Starte den Server einmal (und stoppe ihn), dann wird sie angelegt:', 'The file does not exist yet. Start the server once (and stop it), it will then be created:')}\n$rel');
      return;
    }
    final saved = await Navigator.of(context).push<bool>(MaterialPageRoute(
      builder: (_) => PropertiesEditorPage(path: path, title: label, de: isDe),
    ));
    if (saved == true) {
      log('💾 ${tr('Gespeichert. Server neu starten, damit die Änderung wirkt.', 'Saved. Restart the server for the change to take effect.')}');
    }
  }

  /// Fragt einen Text ab (z. B. Download-Link). null = abgebrochen.
  Future<String?> askText(String title, String hint, {String? initial}) {
    final c = TextEditingController(text: initial ?? '');
    return showDialog<String>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(title),
        content: TextField(
          controller: c,
          autofocus: true,
          decoration: InputDecoration(hintText: hint),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx), child: Text(tr('Abbrechen', 'Cancel'))),
          TextButton(onPressed: () => Navigator.pop(ctx, c.text.trim()), child: const Text('OK')),
        ],
      ),
    );
  }

  Future<int> runAction(ServerImage img, String label, String cmd,
      {String? prompt, String? exportDir, String? input, String? suggestion}) async {
    if (taskBusy.contains(img.id) || busy.containsKey(img.id)) return -1;
    if (running.containsKey(img.id)) {
      log(tr('⚠️ Bitte zuerst den Server stoppen.', '⚠️ Please stop the server first.'));
      return -1;
    }
    if (input == null && prompt != null) {
      input = await askText(label, prompt, initial: suggestion);
      if (input == null || input.isEmpty) {
        log(tr('Abgebrochen (keine Eingabe).', 'Cancelled (no input).'));
        return -1;
      }
    }
    var result = -1;
    final dir = serverPath(img);
    taskBusy.add(img.id);
    refresh();
    log('▶️ $label…');
    try {
      await Directory('$dir/tmp').create(recursive: true);
      final p = await Process.start(
        '/system/bin/sh',
        ['-c', cmd],
        workingDirectory: dir,
        environment: {
          'HOME': dir,
          'TMPDIR': '$dir/tmp',
          'SERVER_DIR': dir,
          'APP_LANG': isDe ? 'de' : 'en',
          if (input != null) 'ACTION_INPUT': input,
        },
      );
      p.stdin.done.catchError((_) {});
      const dec = Utf8Decoder(allowMalformed: true);
      final outF = p.stdout.transform(dec).transform(const LineSplitter()).forEach(log);
      final errF = p.stderr.transform(dec).transform(const LineSplitter()).forEach(log);
      final code = await p.exitCode;
      await Future.wait([outF, errF]);
      log('${code == 0 ? '✅' : '⚠️'} $label ${tr('beendet', 'finished')} (Exit $code)');
      if (code == 0 && exportDir != null) await exportFiles(img, exportDir);
      result = code;
    } catch (e) {
      log('❌ $label: $e');
    } finally {
      taskBusy.remove(img.id);
      refresh();
    }
    return result;
  }

  Future<void> sendCommand(String raw) async {
    final text = raw.trim();
    if (text.isEmpty) return;
    cmdController.clear();
    log('> $text');

    final target = byId(consoleTarget);
    final p = target != null ? running[target.id] : null;
    if (p != null) {
      try {
        p.stdin.writeln(text);
      } catch (e) {
        log('❌ $e');
      }
      return;
    }

    // Kein laufender Server: Befehl als Shell-Kommando ausführen
    final home = (target != null && target.installed) ? serverPath(target) : baseDir.path;
    final cwd = shellCwd.isEmpty ? home : shellCwd;

    if (text == 'cd' || text.startsWith('cd ')) {
      final arg = text.length > 2 ? text.substring(3).trim() : '';
      final path = arg.isEmpty ? home : (arg.startsWith('/') ? arg : '$cwd/$arg');
      final d = Directory(path);
      if (d.existsSync()) {
        shellCwd = d.resolveSymbolicLinksSync();
        log(shellCwd);
      } else {
        log('cd: $arg: ${tr('Ordner nicht gefunden', 'no such directory')}');
      }
      return;
    }

    try {
      final r = await Process.run(
        '/system/bin/sh',
        ['-c', text],
        workingDirectory: cwd,
        environment: {'HOME': home},
      );
      final out = '${r.stdout}${r.stderr}'.trimRight();
      if (out.isNotEmpty) log(out);
    } catch (e) {
      log('❌ $e');
    }
  }

  // ---------------------------------------------------------------- Dialoge

  Future<bool> confirm(String message) async {
    final res = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        backgroundColor: _surface,
        content: Text(message),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx, false),
            child: Text(tr('Abbrechen', 'Cancel'), style: const TextStyle(color: Colors.white54)),
          ),
          TextButton(
            onPressed: () => Navigator.pop(ctx, true),
            child: Text(tr('OK', 'OK'), style: const TextStyle(color: _red)),
          ),
        ],
      ),
    );
    return res ?? false;
  }

  Future<void> editImage([ServerImage? existing]) async {
    final nameC = TextEditingController(text: existing?.name ?? '');
    final urlC = TextEditingController(
        text: existing != null && existing.sourceType == 'url' ? existing.source : '');
    var type = existing?.sourceType ?? 'url';
    var picking = false;
    pickMessage = '';
    String? localPath =
        existing != null && existing.sourceType == 'local' ? existing.source : null;

    final saved = await showDialog<bool>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setD) {
          final valid = nameC.text.trim().isNotEmpty &&
              (type == 'url' ? urlC.text.trim().startsWith('http') : localPath != null);
          return AlertDialog(
            backgroundColor: _surface,
            title: Text(existing == null
                ? tr('➕ Image hinzufügen', '➕ Add image')
                : tr('⚙️ Quelle bearbeiten', '⚙️ Edit source')),
            content: SingleChildScrollView(
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  TextField(
                    controller: nameC,
                    onChanged: (_) => setD(() {}),
                    decoration: InputDecoration(
                      labelText: tr('Name', 'Name'),
                      border: const OutlineInputBorder(),
                      isDense: true,
                    ),
                  ),
                  const SizedBox(height: 16),
                  SegmentedButton<String>(
                    segments: [
                      const ButtonSegment(
                          value: 'url', label: Text('GitHub / URL'), icon: Icon(Icons.cloud_download)),
                      ButtonSegment(
                          value: 'local',
                          label: Text(tr('Lokal', 'Local')),
                          icon: const Icon(Icons.folder_open)),
                    ],
                    selected: {type},
                    onSelectionChanged: (s) => setD(() => type = s.first),
                  ),
                  const SizedBox(height: 16),
                  if (type == 'url' && existing == null) ...[
                    Text(tr('Schnellwahl:', 'Quick pick:'), style: const TextStyle(fontSize: 12, color: Colors.white54)),
                    const SizedBox(height: 6),
                    Wrap(spacing: 6, runSpacing: 6, children: [
                      for (final (icon, label, url) in _presetImages)
                        ChoiceChip(
                          label: Text('$icon $label', style: const TextStyle(fontSize: 12)),
                          selected: urlC.text == url,
                          onSelected: (_) => setD(() {
                            urlC.text = url;
                            if (nameC.text.trim().isEmpty || _presetImages.any((e) => e.$2 == nameC.text)) {
                              nameC.text = label;
                            }
                          }),
                        ),
                    ]),
                    const SizedBox(height: 12),
                  ],
                  if (type == 'url')
                    TextField(
                      controller: urlC,
                      onChanged: (_) => setD(() {}),
                      style: const TextStyle(fontSize: 13),
                      decoration: const InputDecoration(
                        labelText: 'URL (.tar.gz)',
                        hintText: 'https://github.com/.../releases/download/.../server.tar.gz',
                        border: OutlineInputBorder(),
                        isDense: true,
                      ),
                    )
                  else ...[
                    ElevatedButton.icon(
                      style: ElevatedButton.styleFrom(
                          backgroundColor: _border, foregroundColor: Colors.white),
                      icon: const Icon(Icons.attach_file),
                      label: Text(tr('Datei auswählen', 'Choose file')),
                      onPressed: picking
                          ? null
                          : () async {
                              setD(() => picking = true);
                              final p = await pickArchive();
                              if (!ctx.mounted) return;
                              setD(() {
                                picking = false;
                                if (p != null) localPath = p;
                              });
                            },
                    ),
                    if (picking) ...[
                      const SizedBox(height: 8),
                      Row(
                        children: [
                          const SizedBox(
                              width: 16,
                              height: 16,
                              child: CircularProgressIndicator(strokeWidth: 2)),
                          const SizedBox(width: 8),
                          Expanded(
                            child: Text(
                              tr('Kopiere Datei… bei großen Images kann das dauern.',
                                  'Copying file… this can take a while for large images.'),
                              style: const TextStyle(fontSize: 12),
                            ),
                          ),
                        ],
                      ),
                    ],
                    if (!picking && pickMessage.isNotEmpty) ...[
                      const SizedBox(height: 8),
                      Text(pickMessage, style: const TextStyle(fontSize: 12, color: _red)),
                    ],
                    if (localPath != null) ...[
                      const SizedBox(height: 8),
                      Text(
                        '✔ ${localPath!.split('/').last}',
                        style: const TextStyle(fontSize: 12, color: _green),
                        maxLines: 2,
                        overflow: TextOverflow.ellipsis,
                      ),
                    ],
                  ],
                ],
              ),
            ),
            actions: [
              TextButton(
                onPressed: () => Navigator.pop(ctx, false),
                child: Text(tr('Abbrechen', 'Cancel'), style: const TextStyle(color: Colors.white54)),
              ),
              ElevatedButton(
                style: ElevatedButton.styleFrom(backgroundColor: _blue),
                onPressed: valid ? () => Navigator.pop(ctx, true) : null,
                child: Text(tr('Speichern', 'Save'), style: const TextStyle(color: Colors.black)),
              ),
            ],
          );
        },
      ),
    );

    if (saved != true) return;
    final name = nameC.text.trim();
    final source = type == 'url' ? urlC.text.trim() : localPath!;

    if (existing == null) {
      images.add(ServerImage(
        id: DateTime.now().millisecondsSinceEpoch.toString(),
        name: name,
        sourceType: type,
        source: source,
      ));
    } else {
      if (existing.sourceType == 'local' && existing.source != source) {
        await deleteManagedArchive(existing.source);
      }
      existing.name = name;
      existing.sourceType = type;
      existing.source = source;
    }
    await saveConfig();
    refresh();
    log('⚙️ ${tr('Gespeichert', 'Saved')}: $name');
  }

  Future<void> onMenu(String value, ServerImage img) async {
    switch (value) {
      case 'edit':
        await editImage(img);
        break;
      case 'kill':
        killServer(img);
        break;
      case 'reinstall':
        if (await confirm(tr(
            'Image neu laden? Die Programmdateien werden ersetzt, deine Welten bleiben.',
            'Reinstall the image? The program files are replaced, your worlds stay.'))) {
          await install(img);
        }
        break;
      case 'uninstall':
        if (await confirm(tr(
            'Alle Dateien von "${img.name}" löschen (auch Welten/Daten)?',
            'Delete all files of "${img.name}" (including worlds/data)?'))) {
          await uninstall(img);
        }
        break;
      case 'remove':
        if (await confirm(tr('Eintrag "${img.name}" samt Dateien entfernen?',
            'Remove "${img.name}" including its files?'))) {
          if (running.containsKey(img.id)) killServer(img);
          await uninstall(img);
          if (img.sourceType == 'local') await deleteManagedArchive(img.source);
          images.remove(img);
          if (consoleTarget == img.id) consoleTarget = null;
          await saveConfig();
          refresh();
        }
        break;
    }
  }

  // ----------------------------------------------------------- Discord-Bots

  bool isBotImage(ServerImage img) =>
      File('${serverPath(img)}/bot.sh').existsSync() ||
      File('${serverPath(img)}/rootfs/usr/local/bin/Bot-Run').existsSync();

  String botsDir(ServerImage img) => '${serverPath(img)}/rootfs/root/bots';

  final Map<String, String> _botNames = {};
  String botName(String key) => _botNames[key] ?? key.split('/').last;

  /// Liest alle Bots aus rootfs/root/bots/*/bot.json
  List<Map<String, String>> listBots(ServerImage img) {
    final out = <Map<String, String>>[];
    final dir = Directory(botsDir(img));
    if (!dir.existsSync()) return out;
    for (final d in dir.listSync().whereType<Directory>()) {
      final id = d.uri.pathSegments.where((e) => e.isNotEmpty).last;
      final f = File('${d.path}/bot.json');
      if (!f.existsSync()) continue;
      try {
        final j = jsonDecode(f.readAsStringSync()) as Map<String, dynamic>;
        final name = (j['name'] ?? id).toString();
        _botNames['${img.id}/$id'] = name;
        out.add({
          'id': id,
          'name': name,
          'language': (j['language'] ?? '').toString(),
          'description': (j['description'] ?? '').toString(),
          'version': (j['version'] ?? '').toString(),
        });
      } catch (_) {
        out.add({'id': id, 'name': id, 'language': '?', 'description': tr('bot.json ist kaputt', 'bot.json is broken'), 'version': ''});
      }
    }
    out.sort((a, b) => a['name']!.toLowerCase().compareTo(b['name']!.toLowerCase()));
    return out;
  }

  /// Steht noch der Platzhalter-Token in config.env?
  bool botNeedsToken(ServerImage img, String id) {
    final f = File('${botsDir(img)}/$id/config.env');
    if (!f.existsSync()) return false;
    final m = RegExp(r'^\s*(TOKEN|DISCORD_TOKEN|BOT_TOKEN)\s*=(.*)$', multiLine: true).firstMatch(f.readAsStringSync());
    if (m == null) return false;
    final v = m.group(2)!.trim();
    return v.isEmpty || v.contains('DEIN') || v.contains('YOUR');
  }

  /// Installiert eine Bot-.zip (Datei) ins Image – vorhandene Daten/Token bleiben bei Updates.
  Future<void> installBotZip(ServerImage img, String zipPath) async {
    final tmp = File('${serverPath(img)}/rootfs/tmp/upload-bot.zip');
    taskBusy.add(img.id);
    refresh();
    try {
      await tmp.parent.create(recursive: true);
      await File(zipPath).copy(tmp.path);
      final code = await runInImage(img, ['/usr/local/bin/Bot-Add', '/tmp/upload-bot.zip'],
          onOut: (l) {
        if (!l.startsWith('BOT_ID=')) log(l);
      });
      if (code != 0) log('⚠️ ${tr('Bot konnte nicht installiert werden', 'Bot could not be installed')} (Exit $code)');
    } catch (e) {
      log('❌ Bot: $e');
    } finally {
      try {
        if (tmp.existsSync()) await tmp.delete();
      } catch (_) {}
      taskBusy.remove(img.id);
      refresh();
    }
  }

  Future<void> addBotFromFile(ServerImage img) async {
    try {
      final PlatformFile? file = await FilePicker.pickFile(type: FileType.any);
      if (file == null) return;
      if (!file.name.toLowerCase().endsWith('.zip')) {
        log(tr('⚠️ Bitte eine .zip mit deinem Bot-Ordner wählen (siehe Ordnerstruktur).',
            '⚠️ Please choose a .zip containing your bot folder (see folder layout).'));
        return;
      }
      var path = file.path;
      if (path == null || !File(path).existsSync()) {
        final t = File('${(await getTemporaryDirectory()).path}/${file.name}');
        final sink = t.openWrite();
        try {
          await sink.addStream(file.readAsByteStream());
        } finally {
          await sink.close();
        }
        path = t.path;
      }
      await installBotZip(img, path);
    } catch (e) {
      log('❌ ${tr('Datei auswählen fehlgeschlagen', 'Picking the file failed')}: $e');
    }
  }

  Future<void> loadBotCatalog() async {
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 15);
    try {
      final req = await client.getUrl(Uri.parse('https://raw.githubusercontent.com/$_repo/main/bots/catalog.json'));
      req.headers.set('User-Agent', 'ARM64-Server-Manager/$appVersion');
      final resp = await req.close();
      final body = await resp.transform(utf8.decoder).join();
      if (resp.statusCode != 200) throw HttpException('HTTP ${resp.statusCode}');
      botCatalog = ((jsonDecode(body) as Map<String, dynamic>)['bots'] as List)
          .map((e) => Map<String, dynamic>.from(e as Map))
          .toList();
    } catch (e) {
      botCatalog = [];
      log('⚠️ ${tr('Bot-Katalog nicht erreichbar', 'Bot catalog not reachable')}: $e');
    } finally {
      client.close();
      refresh();
    }
  }

  Future<void> installCatalogBot(ServerImage img, Map<String, dynamic> b) async {
    final url = (b['zip'] ?? '').toString();
    if (url.isEmpty) return;
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 20);
    taskBusy.add(img.id);
    refresh();
    try {
      log('⬇️ ${b['name']}…');
      final req = await client.getUrl(Uri.parse(url));
      req.followRedirects = true;
      req.maxRedirects = 8;
      final resp = await req.close();
      if (resp.statusCode != 200) throw HttpException('HTTP ${resp.statusCode}');
      final t = File('${(await getTemporaryDirectory()).path}/catalog-bot.zip');
      final sink = t.openWrite();
      try {
        await sink.addStream(resp);
      } finally {
        await sink.close();
      }
      taskBusy.remove(img.id);
      await installBotZip(img, t.path);
    } catch (e) {
      log('❌ ${b['name']}: $e');
    } finally {
      client.close();
      taskBusy.remove(img.id);
      refresh();
    }
  }

  Future<void> showBotCatalog(ServerImage img) async {
    if (botCatalog == null || botCatalog!.isEmpty) await loadBotCatalog();
    if (!mounted) return;
    final list = botCatalog ?? const [];
    await showModalBottomSheet(
      context: context,
      backgroundColor: _surface,
      isScrollControlled: true,
      builder: (ctx) => DraggableScrollableSheet(
        expand: false,
        initialChildSize: 0.6,
        builder: (_, sc) => ListView(
          controller: sc,
          padding: const EdgeInsets.all(16),
          children: [
            Text('🛒 ${tr('Fertige Bots', 'Ready-made bots')}',
                style: const TextStyle(fontSize: 18, fontWeight: FontWeight.bold, color: _green)),
            const SizedBox(height: 4),
            Text(tr('Installieren, Token eintragen, starten.', 'Install, set the token, start.'),
                style: const TextStyle(fontSize: 12, color: Colors.white54)),
            const SizedBox(height: 12),
            if (list.isEmpty) Text(tr('Gerade keine Bots verfügbar.', 'No bots available right now.')),
            for (final b in list)
              Card(
                color: _surfaceDark,
                child: ListTile(
                  leading: Text((b['icon'] ?? '🤖').toString(), style: const TextStyle(fontSize: 26)),
                  title: Text((b['name'] ?? '').toString()),
                  subtitle: Text('${b['description'] ?? ''}\n${b['language'] ?? ''}',
                      style: const TextStyle(fontSize: 11.5)),
                  isThreeLine: true,
                  trailing: IconButton(
                    icon: const Icon(Icons.download, color: _green),
                    onPressed: () {
                      Navigator.pop(ctx);
                      installCatalogBot(img, b);
                    },
                  ),
                ),
              ),
          ],
        ),
      ),
    );
  }

  Future<void> startBot(ServerImage img, String id) async {
    final key = '${img.id}/$id';
    if (botProcs.containsKey(key)) return;
    final dir = serverPath(img);
    try {
      await requestBackgroundPermissions();
      await Directory('$dir/tmp').create(recursive: true);
      final name = botName(key);
      log('▶️ 🤖 ${tr('Starte', 'Starting')} $name…');
      final p = await Process.start(
        '/system/bin/sh',
        File('$dir/bot.sh').existsSync() ? ['bot.sh', id] : ['run.sh', '/usr/local/bin/Bot-Run', id],
        workingDirectory: dir,
        environment: {'HOME': dir, 'TMPDIR': '$dir/tmp', 'SERVER_DIR': dir, 'APP_LANG': isDe ? 'de' : 'en'},
      );
      p.stdin.done.catchError((_) {});
      botProcs[key] = p;
      refresh();
      await syncService();
      const dec = Utf8Decoder(allowMalformed: true);
      p.stdout.transform(dec).transform(const LineSplitter()).listen((l) => log('[$name] $l'));
      p.stderr.transform(dec).transform(const LineSplitter()).listen((l) => log('[$name] $l'));
      p.exitCode.then((code) {
        botProcs.remove(key);
        log('⏹️ 🤖 $name ${tr('beendet', 'stopped')} (Exit $code)');
        refresh();
        syncService();
      });
    } catch (e) {
      log('❌ Bot: $e');
    }
  }

  void stopBot(ServerImage img, String id) {
    final key = '${img.id}/$id';
    final p = botProcs[key];
    if (p == null) return;
    log('⏹️ 🤖 ${tr('Stoppe', 'Stopping')} ${botName(key)}…');
    p.kill(ProcessSignal.sigterm);
    Future.delayed(const Duration(seconds: 10), () {
      if (botProcs[key] == p) p.kill(ProcessSignal.sigkill);
    });
  }

  Future<void> editBotConfig(ServerImage img, String id) async {
    final f = File('${botsDir(img)}/$id/config.env');
    if (!f.existsSync()) {
      await f.writeAsString('# ${tr('Einstellungen des Bots', 'Bot settings')}\nTOKEN=\n');
    }
    await openEditor(img, '🔑 ${botName('${img.id}/$id')}', 'rootfs/root/bots/$id/config.env');
    if (botProcs.containsKey('${img.id}/$id')) {
      log('ℹ️ ${tr('Bot neu starten, damit die Änderung wirkt.', 'Restart the bot for the change to take effect.')}');
    }
    refresh();
  }

  Future<void> backupBot(ServerImage img, String id) async {
    if (!await chooseBackupTarget()) return;
    await runAction(img, '💾 ${botName('${img.id}/$id')}', 'sh run.sh /usr/local/bin/Bot-Backup "\$ACTION_INPUT"',
        input: id, exportDir: 'rootfs/root/backups');
  }

  Future<void> removeBot(ServerImage img, String id) async {
    final key = '${img.id}/$id';
    if (!await confirm(tr('„${botName(key)}“ mit allen Daten löschen? (Vorher ein Backup machen!)',
        'Delete "${botName(key)}" with all its data? (Make a backup first!)'))) {
      return;
    }
    if (botProcs.containsKey(key)) {
      stopBot(img, id);
      await botProcs[key]?.exitCode.timeout(const Duration(seconds: 15), onTimeout: () => -1);
    }
    try {
      await Directory('${botsDir(img)}/$id').delete(recursive: true);
      autostartBots.remove(key);
      await saveConfig();
      log('🗑️ ${botName(key)} ${tr('gelöscht', 'deleted')}');
    } catch (e) {
      log('❌ $e');
    }
    refresh();
  }

  Future<void> startAutostartBots() async {
    for (final key in autostartBots.toList()) {
      final parts = key.split('/');
      if (parts.length != 2) continue;
      final img = byId(parts[0]);
      if (img == null || !img.installed || !Directory('${botsDir(img)}/${parts[1]}').existsSync()) continue;
      listBots(img);
      await startBot(img, parts[1]);
    }
  }

  Widget botRow(ServerImage img, Map<String, String> b) {
    final id = b['id']!;
    final key = '${img.id}/$id';
    final on = botProcs.containsKey(key);
    final needsToken = botNeedsToken(img, id);
    final lang = b['language']!.toLowerCase().startsWith('py') ? '🐍 Python' : '🟩 Node';
    final locked = taskBusy.contains(img.id);
    Widget small(IconData icon, String label, VoidCallback? onTap, {Color color = _blue}) => TextButton.icon(
          style: TextButton.styleFrom(
              foregroundColor: color, padding: const EdgeInsets.symmetric(horizontal: 8), visualDensity: VisualDensity.compact),
          icon: Icon(icon, size: 18),
          label: Text(label, style: const TextStyle(fontSize: 12)),
          onPressed: onTap,
        );
    return Container(
      margin: const EdgeInsets.only(bottom: 8),
      padding: const EdgeInsets.fromLTRB(12, 10, 4, 4),
      decoration: BoxDecoration(
        color: _surfaceDark,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: on ? _green.withValues(alpha: 0.7) : _border),
      ),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Row(children: [
          Text(on ? '🟢' : '⚪'),
          const SizedBox(width: 8),
          Expanded(
            child: Text(b['name']!, style: const TextStyle(fontWeight: FontWeight.bold)),
          ),
          Text('$lang${b['version']!.isNotEmpty ? ' · v${b['version']}' : ''}',
              style: const TextStyle(fontSize: 11, color: Colors.white54)),
          PopupMenuButton<String>(
            onSelected: (v) async {
              if (v == 'auto') {
                autostartBots.contains(key) ? autostartBots.remove(key) : autostartBots.add(key);
                await saveConfig();
                refresh();
              } else if (v == 'remove') {
                await removeBot(img, id);
              }
            },
            itemBuilder: (_) => [
              CheckedPopupMenuItem(
                  value: 'auto',
                  checked: autostartBots.contains(key),
                  child: Text(tr('Beim App-Start automatisch starten', 'Start automatically with the app'))),
              PopupMenuItem(value: 'remove', child: Text(tr('Bot löschen', 'Delete bot'))),
            ],
          ),
        ]),
        if (b['description']!.isNotEmpty)
          Padding(
            padding: const EdgeInsets.only(top: 2, right: 8),
            child: Text(b['description']!, style: const TextStyle(fontSize: 11.5, color: Colors.white60)),
          ),
        if (needsToken)
          Padding(
            padding: const EdgeInsets.only(top: 6, right: 8),
            child: Text('🔑 ${tr('Noch kein Token – zuerst „Token“ antippen.', 'No token yet – tap "Token" first.')}',
                style: const TextStyle(fontSize: 11.5, color: _orange)),
          ),
        Wrap(children: [
          on
              ? small(Icons.stop, tr('Stoppen', 'Stop'), () => stopBot(img, id), color: _red)
              : small(Icons.play_arrow, tr('Starten', 'Start'), (locked || needsToken) ? null : () => startBot(img, id),
                  color: _green),
          small(Icons.key, 'Token', locked ? null : () => editBotConfig(img, id), color: needsToken ? _orange : _blue),
          small(Icons.article_outlined, 'Log', () => setState(() => tab = 1)),
          small(Icons.save, 'Backup', (locked || on) ? null : () => backupBot(img, id)),
        ]),
      ]),
    );
  }

  List<Widget> botsBody(ServerImage img) {
    final bots = listBots(img);
    final locked = taskBusy.contains(img.id) || busy.containsKey(img.id);
    return [
      Row(children: [
        Text('🤖 ${tr('Deine Bots', 'Your bots')} (${bots.length})',
            style: const TextStyle(fontWeight: FontWeight.bold, color: Colors.white70)),
        const Spacer(),
        if (locked) const SizedBox(width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2)),
      ]),
      const SizedBox(height: 8),
      if (bots.isEmpty)
        Container(
          width: double.infinity,
          padding: const EdgeInsets.all(12),
          margin: const EdgeInsets.only(bottom: 8),
          decoration: BoxDecoration(color: _surfaceDark, borderRadius: BorderRadius.circular(10)),
          child: Text(
            tr('Noch kein Bot. Lade einen fertigen Bot aus dem Katalog oder deinen eigenen als .zip:\n\n'
                    'MeinBot/\n  bot.json        Name, Sprache (python/node), Startdatei\n  config.env      TOKEN=… und Einstellungen\n'
                    '  requirements.txt / package.json\n  bot.py / index.js\n  data/           Daten (werden gesichert)\n  tools/          eigene Skripte',
                'No bot yet. Get a ready-made bot from the catalog or upload your own as .zip:\n\n'
                    'MyBot/\n  bot.json        name, language (python/node), start file\n  config.env      TOKEN=… and settings\n'
                    '  requirements.txt / package.json\n  bot.py / index.js\n  data/           data (gets backed up)\n  tools/          your own scripts'),
            style: const TextStyle(fontSize: 11.5, fontFamily: 'monospace', color: Colors.white70),
          ),
        ),
      for (final b in bots) botRow(img, b),
      const SizedBox(height: 4),
      Row(children: [
        Expanded(
          child: ElevatedButton.icon(
            style: ElevatedButton.styleFrom(
                backgroundColor: _blue, foregroundColor: Colors.black, padding: const EdgeInsets.symmetric(vertical: 12)),
            icon: const Icon(Icons.upload_file),
            label: Text(tr('Eigener Bot (.zip)', 'Own bot (.zip)')),
            onPressed: locked ? null : () => addBotFromFile(img),
          ),
        ),
        const SizedBox(width: 8),
        Expanded(
          child: ElevatedButton.icon(
            style: ElevatedButton.styleFrom(
                backgroundColor: _green, foregroundColor: Colors.black, padding: const EdgeInsets.symmetric(vertical: 12)),
            icon: const Icon(Icons.storefront),
            label: Text(tr('Fertige Bots', 'Ready bots')),
            onPressed: locked ? null : () => showBotCatalog(img),
          ),
        ),
      ]),
      Padding(
        padding: const EdgeInsets.only(top: 6),
        child: Text(
            tr('Gleiche .zip nochmal hochladen = Update. Daten und Token bleiben.',
                'Uploading the same .zip again = update. Data and token are kept.'),
            style: const TextStyle(fontSize: 11, color: Colors.white38)),
      ),
    ];
  }

  // ------------------------------------------------------------- Backup-Ziel

  String get backupTargetLabel =>
      backupDir ?? 'Download/ARM64-Server-Manager';

  /// Fragt, wohin das Backup soll. false = abgebrochen.
  Future<bool> chooseBackupTarget() async {
    final r = await showDialog<String>(
      context: context,
      builder: (ctx) => AlertDialog(
        backgroundColor: _surface,
        title: Text(tr('Backup speichern', 'Save backup')),
        content: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text(tr('Die Welt wird gesichert nach:', 'The world will be saved to:')),
          const SizedBox(height: 8),
          Container(
            width: double.infinity,
            padding: const EdgeInsets.all(10),
            decoration: BoxDecoration(color: _surfaceDark, borderRadius: BorderRadius.circular(8)),
            child: Text('📁 $backupTargetLabel', style: const TextStyle(fontSize: 12)),
          ),
        ]),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx), child: Text(tr('Abbrechen', 'Cancel'))),
          if (backupDir != null)
            TextButton(onPressed: () => Navigator.pop(ctx, 'default'), child: Text(tr('Standard', 'Default'))),
          TextButton(onPressed: () => Navigator.pop(ctx, 'pick'), child: Text(tr('Ordner wählen…', 'Choose folder…'))),
          ElevatedButton(
            style: ElevatedButton.styleFrom(backgroundColor: _green, foregroundColor: Colors.black),
            onPressed: () => Navigator.pop(ctx, 'ok'),
            child: Text(tr('Sichern', 'Back up')),
          ),
        ],
      ),
    );
    if (r == null) return false;
    if (r == 'default') {
      backupDir = null;
      await saveConfig();
      return chooseBackupTarget();
    }
    if (r == 'pick') {
      final dir = await FilePicker.getDirectoryPath(
          dialogTitle: tr('Ordner für Backups wählen', 'Choose a folder for backups'));
      if (dir != null && dir.isNotEmpty && dir != '/') {
        backupDir = dir;
        await saveConfig();
      }
      return chooseBackupTarget();
    }
    return true;
  }

  // -------------------------------------------------------------- Updates

  /// Fragt GitHub nach dem neuesten Release. silent = ohne Meldung, wenn nichts da ist.
  Future<void> checkForUpdate({bool silent = true}) async {
    if (updateChecking) return;
    updateChecking = true;
    refresh();
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 15);
    try {
      final req = await client.getUrl(Uri.parse('https://api.github.com/repos/$_repo/releases/latest'));
      req.headers.set('Accept', 'application/vnd.github+json');
      req.headers.set('User-Agent', 'ARM64-Server-Manager/$appVersion');
      final resp = await req.close();
      final body = await resp.transform(utf8.decoder).join();
      if (resp.statusCode != 200) throw HttpException('HTTP ${resp.statusCode}');
      final j = jsonDecode(body) as Map<String, dynamic>;
      final tag = (j['tag_name'] ?? '') as String;
      String? apk;
      for (final a in (j['assets'] as List? ?? const [])) {
        final name = (a['name'] ?? '') as String;
        if (name.toLowerCase().endsWith('.apk')) apk = a['browser_download_url'] as String?;
      }
      if (tag.isNotEmpty && apk != null && isNewer(tag, appVersion)) {
        update = {'tag': tag, 'notes': (j['body'] ?? '') as String, 'apk': apk};
        log('🆕 ${tr('Update verfügbar', 'Update available')}: $tag');
      } else {
        update = null;
        if (!silent) log('✅ ${tr('Du hast die neueste Version', 'You have the latest version')} ($appVersion).');
      }
    } catch (e) {
      if (!silent) log('⚠️ ${tr('Update-Prüfung fehlgeschlagen', 'Update check failed')}: $e');
    } finally {
      client.close();
      updateChecking = false;
      refresh();
    }
  }

  /// Lädt die neue APK und öffnet den Android-Installer.
  Future<void> installUpdate() async {
    final u = update;
    if (u == null || updateProgress != null) return;
    if (running.isNotEmpty &&
        !await confirm(tr('Es läuft noch ein Server. Beim Update wird die App neu gestartet und der Server stoppt. Weiter?',
            'A server is still running. Updating restarts the app and the server stops. Continue?'))) {
      return;
    }
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 20);
    try {
      updateProgress = 0;
      refresh();
      final dir = await getTemporaryDirectory();
      final file = File('${dir.path}/ARM64-Server-Manager-${u['tag']}.apk');
      final req = await client.getUrl(Uri.parse(u['apk']!));
      req.followRedirects = true;
      req.maxRedirects = 8;
      final resp = await req.close();
      if (resp.statusCode != 200) throw HttpException('HTTP ${resp.statusCode}');
      final total = resp.contentLength;
      final sink = file.openWrite();
      var got = 0;
      try {
        await for (final chunk in resp) {
          sink.add(chunk);
          got += chunk.length;
          if (total > 0) {
            final p = got / total;
            if ((p - (updateProgress ?? 0)) > 0.01 || p == 1) {
              updateProgress = p;
              refresh();
            }
          }
        }
      } finally {
        await sink.close();
      }
      log('📦 ${tr('Update geladen – Installer öffnet sich…', 'Update downloaded – opening installer…')}');
      final r = await OpenFilex.open(file.path, type: 'application/vnd.android.package-archive');
      if (r.type != ResultType.done) {
        log('⚠️ ${tr('Installer konnte nicht geöffnet werden', 'Could not open the installer')}: ${r.message}\n'
            '${tr('Erlaube der App „Unbekannte Apps installieren“ in den Android-Einstellungen und versuche es nochmal.', 'Allow the app to "install unknown apps" in Android settings and try again.')}');
      }
    } catch (e) {
      log('❌ Update: $e');
    } finally {
      client.close();
      updateProgress = null;
      refresh();
    }
  }

  void showPatchNotes() {
    final u = update;
    if (u == null) return;
    showDialog(
      context: context,
      builder: (ctx) => AlertDialog(
        backgroundColor: _surface,
        title: Text('🆕 ${u['tag']}'),
        content: SingleChildScrollView(
          child: SelectableText(u['notes']!.isEmpty ? tr('Keine Patchnotes.', 'No patch notes.') : u['notes']!,
              style: const TextStyle(fontSize: 13)),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx), child: Text(tr('Später', 'Later'))),
          TextButton(
              onPressed: () {
                Navigator.pop(ctx);
                installUpdate();
              },
              child: Text(tr('Jetzt aktualisieren', 'Update now'))),
        ],
      ),
    );
  }

  Widget updateBanner() {
    final u = update!;
    return Card(
      color: _surfaceDark,
      shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(12), side: BorderSide(color: _green.withValues(alpha: 0.7))),
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Row(children: [
            const Text('🆕', style: TextStyle(fontSize: 20)),
            const SizedBox(width: 8),
            Expanded(
              child: Text('${tr('Neue Version', 'New version')} ${u['tag']}  ·  ${tr('du hast', 'you have')} $appVersion',
                  style: const TextStyle(fontWeight: FontWeight.bold, color: _green)),
            ),
          ]),
          if (updateProgress != null) ...[
            const SizedBox(height: 10),
            LinearProgressIndicator(value: updateProgress),
          ],
          const SizedBox(height: 10),
          Row(children: [
            TextButton.icon(
              icon: const Icon(Icons.article_outlined),
              label: Text(tr('Was ist neu?', "What's new?")),
              onPressed: showPatchNotes,
            ),
            const Spacer(),
            ElevatedButton.icon(
              style: ElevatedButton.styleFrom(backgroundColor: _green, foregroundColor: Colors.black),
              icon: const Icon(Icons.system_update),
              label: Text(updateProgress != null
                  ? '${((updateProgress ?? 0) * 100).round()} %'
                  : tr('Aktualisieren', 'Update')),
              onPressed: updateProgress != null ? null : installUpdate,
            ),
          ]),
        ]),
      ),
    );
  }

  // ------------------------------------------------------------------- UI

  Widget imageCard(ServerImage img) {
    final isRunning = running.containsKey(img.id);
    final isBusy = busy.containsKey(img.id);
    final botsOn = botProcs.keys.where((k) => k.startsWith('${img.id}/')).length;
    final status = botsOn > 0
        ? tr('$botsOn Bot${botsOn == 1 ? '' : 's'} online', '$botsOn bot${botsOn == 1 ? '' : 's'} online')
        : isRunning
            ? tr('Läuft', 'Running')
            : img.installed
                ? tr('Installiert', 'Installed')
                : tr('Nicht installiert', 'Not installed');
    final statusColor = (isRunning || botsOn > 0) ? _green : (img.installed ? _blue : _grey);

    return Card(
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Expanded(
                  child: Text(img.name,
                      style: const TextStyle(
                          fontSize: 17, fontWeight: FontWeight.bold, color: _green)),
                ),
                Chip(
                  label: Text(status, style: const TextStyle(fontSize: 11, color: Colors.black)),
                  backgroundColor: statusColor,
                  visualDensity: VisualDensity.compact,
                ),
                PopupMenuButton<String>(
                  onSelected: (v) => onMenu(v, img),
                  itemBuilder: (_) => [
                    PopupMenuItem(
                        value: 'edit', child: Text(tr('Quelle ändern', 'Change source'))),
                    if (isRunning)
                      PopupMenuItem(
                          value: 'kill', child: Text(tr('Hart beenden', 'Force kill'))),
                    if (img.installed && !isRunning)
                      PopupMenuItem(
                          value: 'reinstall', child: Text(tr('Image neu laden', 'Reinstall image'))),
                    if (img.installed && !isRunning)
                      PopupMenuItem(
                          value: 'uninstall', child: Text(tr('Deinstallieren', 'Uninstall'))),
                    if (!isRunning)
                      PopupMenuItem(
                          value: 'remove', child: Text(tr('Eintrag entfernen', 'Remove entry'))),
                  ],
                ),
              ],
            ),
            const SizedBox(height: 4),
            Text(
              '${img.sourceType == 'url' ? '🌐' : '📁'} ${img.sourceType == 'url' ? img.source : img.source.split('/').last}',
              style: const TextStyle(fontSize: 11, color: Colors.white54),
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
            ),
            if (isBusy) ...[
              const SizedBox(height: 10),
              LinearProgressIndicator(value: busy[img.id]),
            ],
            const SizedBox(height: 12),
            ...cardBody(img, isRunning, isBusy),
          ],
        ),
      ),
    );
  }

  // ------------------------------------------------ Karte: Einrichtung + Kacheln

  String get _p => '/rootfs/root/paper-server';

  bool isPaper(ServerImage img) =>
      File('${serverPath(img)}/rootfs/usr/local/bin/Paper-Run').existsSync() ||
      (actions[img.id] ?? const []).any((a) => (a['cmd'] ?? '').contains('floodgate.sh'));

  bool isBedrock(ServerImage img) =>
      !isPaper(img) &&
      (File('${serverPath(img)}/rootfs/usr/local/bin/Minecraft').existsSync() ||
          (actions[img.id] ?? const []).any((a) => (a['edit'] ?? '').contains('minecraft-server')));

  Map<String, String>? actionWith(ServerImage img, bool Function(Map<String, String>) test) {
    for (final a in actions[img.id] ?? const <Map<String, String>>[]) {
      if (test(a)) return a;
    }
    return null;
  }

  Map<String, String>? updateAction(ServerImage img) =>
      actionWith(img, (a) => (a['cmd'] ?? '').contains('update.sh'));

  /// Nötig zum Starten (Bedrock-Freischaltung ist ein Extra)
  bool canStart(ServerImage img) {
    final st = setupSteps(img);
    return isPaper(img) ? st[0].$3 && st[1].$3 : st.every((s) => s.$3);
  }

  /// Einrichtungs-Schritte: (Titel, Erklärung, erledigt?)
  List<(String, String, bool)> setupSteps(ServerImage img) {
    final d = serverPath(img);
    if (isPaper(img)) {
      final jar = File('$d$_p/paper.jar').existsSync();
      final eulaFile = File('$d$_p/eula.txt');
      final eula = eulaFile.existsSync() && RegExp(r'^eula=true', multiLine: true, caseSensitive: false)
          .hasMatch(eulaFile.readAsStringSync());
      final geyser = File('$d$_p/plugins/Geyser-Spigot/config.yml');
      final bedrock = geyser.existsSync() &&
          RegExp(r'auth-type:\s*floodgate').hasMatch(geyser.readAsStringSync());
      return [
        (tr('Server herunterladen', 'Download server'),
            tr('Neueste Paper-Version + Geyser/Floodgate', 'Latest Paper version + Geyser/Floodgate'), jar),
        (tr('Minecraft-EULA akzeptieren', 'Accept Minecraft EULA'),
            tr('Pflicht von Mojang, einmalig', 'Required by Mojang, once'), eula),
        (tr('Bedrock-Spieler freischalten', 'Enable Bedrock players'),
            tr('Handy/Konsole kann mit Java zusammen spielen', 'Phone/console can play together with Java'), bedrock),
      ];
    }
    if (isBedrock(img)) {
      return [
        (tr('Bedrock-Server herunterladen', 'Download Bedrock server'),
            tr('Link von minecraft.net (Linux-Version)', 'Link from minecraft.net (Linux version)'),
            File('$d/rootfs/root/minecraft-server/bedrock_server').existsSync()),
      ];
    }
    return [];
  }

  /// Wartet, bis der Server läuft ("Done (…)") oder sich beendet. true = lief hoch.
  Future<bool> startAndWaitUntilReady(ServerImage img, {Duration timeout = const Duration(minutes: 8)}) async {
    final ready = Completer<bool>();
    lineHooks[img.id] = (l) {
      if (!ready.isCompleted && RegExp(r'Done \(|Server started').hasMatch(l)) ready.complete(true);
    };
    await startServer(img);
    final p = running[img.id];
    if (p == null) {
      lineHooks.remove(img.id);
      return false;
    }
    p.exitCode.then((_) {
      if (!ready.isCompleted) ready.complete(false);
    });
    final ok = await ready.future.timeout(timeout, onTimeout: () => false);
    lineHooks.remove(img.id);
    return ok;
  }

  Future<void> stopAndWait(ServerImage img) async {
    final p = running[img.id];
    if (p == null) return;
    stopServer(img);
    await p.exitCode.timeout(const Duration(seconds: 30), onTimeout: () => -1);
    await Future.delayed(const Duration(milliseconds: 500));
  }

  /// Ein Knopf: macht alle offenen Schritte nacheinander.
  Future<void> runWizard(ServerImage img) async {
    if (wizard.containsKey(img.id)) return;
    void step(String t) {
      wizard[img.id] = t;
      refresh();
    }

    try {
      final d = serverPath(img);
      if (isBedrock(img)) {
        final up = updateAction(img);
        if (up == null) return;
        step(tr('Lade Bedrock-Server…', 'Downloading Bedrock server…'));
        await runAction(img, tr('Server herunterladen', 'Download server'), up['cmd']!,
            prompt: tr('Direkter Download-Link (.zip, Linux) von minecraft.net/download/server/bedrock',
                'Direct download link (.zip, Linux) from minecraft.net/download/server/bedrock'));
        return;
      }
      if (!isPaper(img)) return;
      var steps = setupSteps(img);
      // 1) Download
      if (!steps[0].$3) {
        final up = updateAction(img);
        if (up == null) return;
        step(tr('1/3 · Lade Paper + Geyser…', '1/3 · Downloading Paper + Geyser…'));
        final code = await runAction(img, tr('Server herunterladen', 'Download server'), up['cmd']!, input: 'latest');
        if (code != 0) {
          log(tr('❌ Download fehlgeschlagen – Internet/Netzwerk-Berechtigung der App prüfen.',
              '❌ Download failed – check internet / the app\'s network permission.'));
          return;
        }
      }
      // 2) EULA – direkt schreiben, kein Extra-Start nötig
      steps = setupSteps(img);
      if (!steps[1].$3) {
        step(tr('2/3 · EULA…', '2/3 · EULA…'));
        final ok = await confirm(tr(
            'Mojang verlangt, dass du die Minecraft-EULA akzeptierst:\nhttps://aka.ms/MinecraftEULA\n\nAkzeptieren?',
            'Mojang requires you to accept the Minecraft EULA:\nhttps://aka.ms/MinecraftEULA\n\nAccept?'));
        if (!ok) {
          log(tr('EULA nicht akzeptiert – ohne geht der Server nicht.', 'EULA not accepted – the server cannot run without it.'));
          return;
        }
        final f = File('$d$_p/eula.txt');
        await f.parent.create(recursive: true);
        await f.writeAsString('# accepted in ARM64 Server Manager – https://aka.ms/MinecraftEULA\neula=true\n');
        log('✅ ${tr('EULA akzeptiert.', 'EULA accepted.')}');
      }
      // 3) Bedrock: Geyser legt seine Konfiguration erst beim ersten Start an
      steps = setupSteps(img);
      if (!steps[2].$3) {
        final fg = actionWith(img, (a) => (a['cmd'] ?? '').contains('floodgate.sh'));
        if (fg != null) {
          if (!File('$d$_p/plugins/Geyser-Spigot/config.yml').existsSync()) {
            step(tr('3/3 · Erster Start (dauert 1–3 Min.)…', '3/3 · First start (takes 1–3 min)…'));
            final up = await startAndWaitUntilReady(img);
            if (running.containsKey(img.id)) {
              step(tr('3/3 · Stoppe wieder…', '3/3 · Stopping again…'));
              await stopAndWait(img);
            }
            if (!up) {
              log(tr('⚠️ Der Server ist beim ersten Start nicht hochgekommen – Ausgabe in der Konsole prüfen.',
                  '⚠️ The server did not come up on first start – check the console output.'));
            }
          }
          step(tr('3/3 · Bedrock freischalten…', '3/3 · Enabling Bedrock…'));
          await runAction(img, tr('Bedrock-Spieler freischalten', 'Enable Bedrock players'), fg['cmd']!);
        }
      }
      if (setupSteps(img).every((s) => s.$3)) {
        log('🎉 ${tr('Fertig eingerichtet! Tippe auf „Starten“.', 'All set up! Tap "Start".')}');
      }
    } finally {
      wizard.remove(img.id);
      refresh();
    }
  }

  Widget setupBox(ServerImage img) {
    final steps = setupSteps(img);
    final open = steps.where((s) => !s.$3).length;
    final running = wizard[img.id];
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: _surfaceDark,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: _orange.withValues(alpha: 0.6)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text('🧭 ${tr('Einrichtung', 'Setup')} – ${steps.length - open}/${steps.length}',
              style: const TextStyle(fontWeight: FontWeight.bold, color: _orange)),
          const SizedBox(height: 8),
          for (final (i, st) in steps.indexed)
            Padding(
              padding: const EdgeInsets.only(bottom: 6),
              child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text(st.$3 ? '✅' : '${i + 1}️⃣', style: const TextStyle(fontSize: 16)),
                const SizedBox(width: 8),
                Expanded(
                  child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                    Text(st.$1,
                        style: TextStyle(
                            fontWeight: FontWeight.w600,
                            color: st.$3 ? Colors.white54 : Colors.white,
                            decoration: st.$3 ? TextDecoration.lineThrough : null)),
                    Text(st.$2, style: const TextStyle(fontSize: 11, color: Colors.white54)),
                  ]),
                ),
              ]),
            ),
          const SizedBox(height: 4),
          SizedBox(
            width: double.infinity,
            child: ElevatedButton.icon(
              style: ElevatedButton.styleFrom(
                  backgroundColor: _orange,
                  foregroundColor: Colors.black,
                  padding: const EdgeInsets.symmetric(vertical: 12)),
              icon: running != null
                  ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2, color: Colors.black))
                  : const Icon(Icons.auto_fix_high),
              label: Text(running ??
                  (open == steps.length
                      ? tr('Alles automatisch einrichten', 'Set up everything automatically')
                      : tr('Restliche Schritte erledigen', 'Finish the remaining steps'))),
              onPressed: running != null || taskBusy.contains(img.id) ? null : () => runWizard(img),
            ),
          ),
        ],
      ),
    );
  }

  /// Erklärung + Symbol für bekannte Aktionen aus actions.json
  (IconData, String, String) describe(ServerImage img, Map<String, String> a) {
    final cmd = a['cmd'] ?? '';
    final edit = a['edit'] ?? '';
    if (cmd.contains('update.sh')) {
      return (Icons.system_update, tr('Server aktualisieren', 'Update server'),
          isPaper(img) ? tr('Neueste Minecraft-Version laden', 'Get the newest Minecraft version')
                       : tr('Neue Version von minecraft.net', 'New version from minecraft.net'));
    }
    if (cmd.contains('backup.sh')) {
      return (Icons.save, tr('Backup erstellen', 'Create backup'),
          tr('Welt sichern – Ordner frei wählbar', 'Back up the world – any folder you like'));
    }
    if (edit.contains('server.properties')) {
      return (Icons.tune, tr('Einstellungen', 'Settings'),
          tr('Name, Spielmodus, Schwierigkeit, Spieler', 'Name, game mode, difficulty, players'));
    }
    if (edit.contains('launcher.properties')) {
      return (Icons.memory, tr('Arbeitsspeicher', 'Memory (RAM)'),
          tr('Wie viel RAM der Server bekommt', 'How much RAM the server gets'));
    }
    if (cmd.contains('eula.sh')) {
      return (Icons.gavel, tr('EULA akzeptieren', 'Accept EULA'), tr('Pflicht von Mojang', 'Required by Mojang'));
    }
    if (cmd.contains('floodgate.sh')) {
      return (Icons.phone_android, tr('Bedrock freischalten', 'Enable Bedrock'),
          tr('Geyser neu einrichten', 'Set up Geyser again'));
    }
    return (a['edit'] != null ? Icons.settings : Icons.build, a['label']!, '');
  }

  Widget tile(IconData icon, String title, String sub, VoidCallback? onTap, {Color color = _blue}) {
    return SizedBox(
      width: 160,
      child: Material(
        color: _surfaceDark,
        borderRadius: BorderRadius.circular(10),
        child: InkWell(
          borderRadius: BorderRadius.circular(10),
          onTap: onTap,
          child: Opacity(
            opacity: onTap == null ? 0.45 : 1,
            child: Padding(
              padding: const EdgeInsets.all(10),
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Icon(icon, color: color, size: 22),
                const SizedBox(height: 6),
                Text(title, style: const TextStyle(fontWeight: FontWeight.w600, fontSize: 13)),
                if (sub.isNotEmpty)
                  Text(sub, style: const TextStyle(fontSize: 10.5, color: Colors.white54), maxLines: 2),
              ]),
            ),
          ),
        ),
      ),
    );
  }

  List<Widget> cardBody(ServerImage img, bool isRunning, bool isBusy) {
    final locked = isBusy || taskBusy.contains(img.id) || wizard.containsKey(img.id);
    if (!img.installed) {
      return [
        SizedBox(
          width: double.infinity,
          child: ElevatedButton.icon(
            style: ElevatedButton.styleFrom(
                backgroundColor: _orange, foregroundColor: Colors.black, padding: const EdgeInsets.symmetric(vertical: 12)),
            icon: const Icon(Icons.download),
            label: Text(tr('Installieren', 'Install')),
            onPressed: isBusy ? null : () => install(img),
          ),
        ),
      ];
    }
    if (isBotImage(img)) return botsBody(img);
    final steps = setupSteps(img);
    final setupDone = steps.every((s) => s.$3);
    final hidden = <String>{
      if (isPaper(img)) ...['eula.sh', if (!setupDone) 'floodgate.sh'],
    };
    final acts = (actions[img.id] ?? const <Map<String, String>>[])
        .where((a) => !hidden.any((h) => (a['cmd'] ?? '').contains(h)))
        .toList();
    return [
      if (!setupDone && !isRunning) ...[setupBox(img), const SizedBox(height: 12)],
      // Hauptknöpfe
      Row(children: [
        Expanded(
          child: isRunning
              ? ElevatedButton.icon(
                  style: ElevatedButton.styleFrom(
                      backgroundColor: _red, foregroundColor: Colors.black, padding: const EdgeInsets.symmetric(vertical: 12)),
                  icon: const Icon(Icons.stop),
                  label: Text(tr('Stoppen', 'Stop')),
                  onPressed: wizard.containsKey(img.id) ? null : () => stopServer(img),
                )
              : ElevatedButton.icon(
                  style: ElevatedButton.styleFrom(
                      backgroundColor: _green, foregroundColor: Colors.black, padding: const EdgeInsets.symmetric(vertical: 12)),
                  icon: const Icon(Icons.play_arrow),
                  label: Text(tr('Starten', 'Start')),
                  onPressed: locked || !canStart(img) ? null : () => startServer(img),
                ),
        ),
        const SizedBox(width: 8),
        ElevatedButton.icon(
          style: ElevatedButton.styleFrom(
              backgroundColor: _border, foregroundColor: Colors.white, padding: const EdgeInsets.symmetric(vertical: 12, horizontal: 14)),
          icon: const Icon(Icons.terminal),
          label: Text(tr('Konsole', 'Console')),
          onPressed: () => setState(() {
            consoleTarget = img.id;
            shellCwd = '';
            tab = 1;
          }),
        ),
      ]),
      if (!canStart(img) && !isRunning)
        Padding(
          padding: const EdgeInsets.only(top: 6),
          child: Text(tr('„Starten“ geht, sobald die Einrichtung fertig ist.', '"Start" works once setup is done.'),
              style: const TextStyle(fontSize: 11, color: Colors.white54)),
        ),
      const SizedBox(height: 14),
      Row(children: [
        Text(tr('Verwalten', 'Manage'), style: const TextStyle(fontWeight: FontWeight.bold, color: Colors.white70)),
        const SizedBox(width: 8),
        if (isRunning)
          Flexible(
            child: Text(tr('– nur wenn der Server gestoppt ist', '– only while the server is stopped'),
                style: const TextStyle(fontSize: 11, color: Colors.white38)),
          ),
      ]),
      const SizedBox(height: 8),
      Wrap(spacing: 8, runSpacing: 8, children: [
        for (final a in acts)
          () {
            final (icon, title, sub) = describe(img, a);
            final isUpdate = (a['cmd'] ?? '').contains('update.sh');
            return tile(
              icon,
              title,
              sub,
              (isRunning || locked)
                  ? null
                  : () async {
                      if (a['edit'] != null) return openEditor(img, title, a['edit']!);
                      if ((a['cmd'] ?? '').contains('backup.sh') && !await chooseBackupTarget()) return;
                      await runAction(img, title, a['cmd']!,
                          prompt: a['prompt'] == null
                              ? null
                              : (isUpdate && isPaper(img)
                                  ? tr('Minecraft-Version: „latest“ = neueste, oder z. B. 1.21.8',
                                      'Minecraft version: "latest" = newest, or e.g. 1.21.8')
                                  : a['prompt']),
                          suggestion: isUpdate && isPaper(img) ? 'latest' : null,
                          exportDir: a['export']);
                    },
              color: isUpdate ? _green : _blue,
            );
          }(),
        tile(Icons.restore, tr('Backup einspielen', 'Restore backup'),
            tr('Welt aus einer Sicherung zurückholen', 'Bring back a world from a backup'),
            (isRunning || locked) ? null : () => restoreBackup(img)),
      ]),
    ];
  }

  Widget serversTab() {
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 16, 16, 90),
      children: [
        if (update != null) updateBanner(),
        for (final img in images) imageCard(img),
        if (images.isEmpty)
          Padding(
            padding: const EdgeInsets.all(32),
            child: Center(
              child: Text(tr('Noch kein Image. Tippe auf „Image hinzufügen“.',
                  'No image yet. Tap "Add image".')),
            ),
          ),
      ],
    );
  }

  Widget consoleTab() {
    final target = byId(consoleTarget)?.id;
    final targetRunning = target != null && running.containsKey(target);

    return Padding(
      padding: const EdgeInsets.all(12),
      child: Column(
        children: [
          Row(
            children: [
              Expanded(
                child: DropdownButton<String?>(
                  isExpanded: true,
                  value: target,
                  dropdownColor: _surface,
                  underline: const SizedBox(),
                  items: [
                    DropdownMenuItem<String?>(
                        value: null, child: Text(tr('Allgemein (App-Ordner)', 'General (app folder)'))),
                    for (final i in images.where((i) => i.installed))
                      DropdownMenuItem<String?>(
                        value: i.id,
                        child: Text('${running.containsKey(i.id) ? '🟢' : '⚪'} ${i.name}'),
                      ),
                  ],
                  onChanged: (v) => setState(() {
                    consoleTarget = v;
                    shellCwd = '';
                  }),
                ),
              ),
              IconButton(
                tooltip: tr('Konsole leeren', 'Clear console'),
                icon: const Icon(Icons.delete_sweep),
                onPressed: () => setState(() => logLines.clear()),
              ),
            ],
          ),
          const SizedBox(height: 6),
          Expanded(
            child: Container(
              width: double.infinity,
              padding: const EdgeInsets.all(10),
              decoration: BoxDecoration(
                color: _console,
                borderRadius: BorderRadius.circular(12),
                border: Border.all(color: _border),
              ),
              child: SelectionArea(
                child: ListView.builder(
                  controller: logScroll,
                  itemCount: logLines.length,
                  itemBuilder: (_, i) => Text(
                    logLines[i],
                    style: const TextStyle(fontFamily: 'monospace', fontSize: 12, color: _green),
                  ),
                ),
              ),
            ),
          ),
          const SizedBox(height: 8),
          Row(
            children: [
              Expanded(
                child: TextField(
                  controller: cmdController,
                  autocorrect: false,
                  enableSuggestions: false,
                  style: const TextStyle(fontFamily: 'monospace', fontSize: 14),
                  onSubmitted: sendCommand,
                  decoration: InputDecoration(
                    hintText: targetRunning
                        ? tr('Befehl an Server (z. B. list, say Hallo)', 'Command to server (e.g. list, say hi)')
                        : tr('Shell-Befehl (z. B. ls, cd bedrock)', 'Shell command (e.g. ls, cd bedrock)'),
                    prefixText: targetRunning ? '» ' : r'$ ',
                    border: const OutlineInputBorder(),
                    isDense: true,
                  ),
                ),
              ),
              const SizedBox(width: 8),
              IconButton.filled(
                icon: const Icon(Icons.send),
                onPressed: () => sendCommand(cmdController.text),
              ),
            ],
          ),
        ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: Row(children: [
          Image.asset('assets/logo.png', width: 30, height: 30,
              errorBuilder: (_, __, ___) => const Text('⚙️')),
          const SizedBox(width: 10),
          const Flexible(child: Text('ARM64 Server Manager', overflow: TextOverflow.ellipsis)),
        ]),
        backgroundColor: _surfaceDark,
        actions: [
          IconButton(
            tooltip: tr('Nach Updates suchen', 'Check for updates'),
            icon: updateChecking
                ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2))
                : Badge(isLabelVisible: update != null, child: const Icon(Icons.system_update)),
            onPressed: () => update != null ? showPatchNotes() : checkForUpdate(silent: false),
          ),
          TextButton(
            onPressed: () {
              setState(() => isDe = !isDe);
              saveConfig();
            },
            child: Text(isDe ? '🇩🇪 DE' : '🇺🇸 EN', style: const TextStyle(color: Colors.white)),
          ),
          const SizedBox(width: 6),
        ],
      ),
      body: !ready
          ? const Center(child: CircularProgressIndicator())
          : IndexedStack(index: tab, children: [serversTab(), consoleTab()]),
      floatingActionButton: (ready && tab == 0)
          ? FloatingActionButton.extended(
              backgroundColor: _blue,
              foregroundColor: Colors.black,
              icon: const Icon(Icons.add),
              label: Text(tr('Image hinzufügen', 'Add image')),
              onPressed: () => editImage(),
            )
          : null,
      bottomNavigationBar: NavigationBar(
        backgroundColor: _surfaceDark,
        selectedIndex: tab,
        onDestinationSelected: (i) => setState(() => tab = i),
        destinations: [
          NavigationDestination(icon: const Icon(Icons.dns), label: tr('Server', 'Servers')),
          NavigationDestination(icon: const Icon(Icons.terminal), label: tr('Konsole', 'Console')),
        ],
      ),
    );
  }
}


/// Einfacher Editor für *.properties-Dateien: ein Feld pro Eintrag,
/// Kommentare und Reihenfolge bleiben beim Speichern erhalten.
class PropertiesEditorPage extends StatefulWidget {
  final String path;
  final String title;
  final bool de;
  const PropertiesEditorPage({super.key, required this.path, required this.title, required this.de});

  @override
  State<PropertiesEditorPage> createState() => _PropertiesEditorPageState();
}

class _PropertiesEditorPageState extends State<PropertiesEditorPage> {
  /// Geheime Felder, die gerade sichtbar geschaltet sind
  final Set<int> shown = {};
  static const Map<String, List<String>> _choices = {
    'gamemode': ['survival', 'creative', 'adventure'],
    'difficulty': ['peaceful', 'easy', 'normal', 'hard'],
    'default-player-permission-level': ['visitor', 'member', 'operator'],
    'level-type': ['DEFAULT', 'FLAT', 'LEGACY'],
    'server-authoritative-movement': ['client-auth', 'server-auth', 'server-auth-with-rewind'],
  };

  List<String> lines = [];
  final Map<int, TextEditingController> ctrls = {};
  final Map<int, String> keys = {};
  bool loading = true;
  String? error;

  String tr(String de, String en) => widget.de ? de : en;

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    for (final c in ctrls.values) {
      c.dispose();
    }
    super.dispose();
  }

  Future<void> _load() async {
    try {
      final text = await File(widget.path).readAsString();
      lines = text.replaceAll('\r\n', '\n').split('\n');
      for (var i = 0; i < lines.length; i++) {
        final l = lines[i];
        if (l.trim().isEmpty || l.trimLeft().startsWith('#')) continue;
        final idx = l.indexOf('=');
        if (idx <= 0) continue;
        keys[i] = l.substring(0, idx).trim();
        ctrls[i] = TextEditingController(text: l.substring(idx + 1));
      }
    } catch (e) {
      error = '$e';
    }
    if (mounted) setState(() => loading = false);
  }

  Future<void> _save() async {
    final out = <String>[];
    for (var i = 0; i < lines.length; i++) {
      final c = ctrls[i];
      if (c == null) {
        out.add(lines[i]);
      } else {
        final v = c.text.replaceAll('\n', ' ').replaceAll('\r', '').trim();
        out.add('${keys[i]}=$v');
      }
    }
    try {
      await File(widget.path).writeAsString(out.join('\n'));
      if (mounted) Navigator.of(context).pop(true);
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('❌ $e')));
      }
    }
  }

  Widget _row(int i) {
    final key = keys[i]!;
    final c = ctrls[i]!;
    final v = c.text.trim().toLowerCase();
    if (v == 'true' || v == 'false') {
      return SwitchListTile(
        title: Text(key),
        value: v == 'true',
        onChanged: (b) => setState(() => c.text = b ? 'true' : 'false'),
      );
    }
    final opts = _choices[key];
    // Geheime Felder (z. B. Discord-Bot-Token) verdeckt anzeigen
    final secret = RegExp(r'token|secret|password|passwort|api[_-]?key', caseSensitive: false).hasMatch(key);
    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 6),
      child: TextField(
        controller: c,
        obscureText: secret && !shown.contains(i),
        autocorrect: !secret,
        enableSuggestions: !secret,
        decoration: InputDecoration(
          labelText: key,
          border: const OutlineInputBorder(),
          suffixIcon: secret
              ? IconButton(
                  icon: Icon(shown.contains(i) ? Icons.visibility_off : Icons.visibility),
                  onPressed: () => setState(() => shown.contains(i) ? shown.remove(i) : shown.add(i)),
                )
              : opts == null
              ? null
              : PopupMenuButton<String>(
                  icon: const Icon(Icons.arrow_drop_down),
                  onSelected: (o) => setState(() => c.text = o),
                  itemBuilder: (_) => [for (final o in opts) PopupMenuItem(value: o, child: Text(o))],
                ),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: Text(widget.title),
        actions: [
          IconButton(
            tooltip: tr('Speichern', 'Save'),
            icon: const Icon(Icons.save),
            onPressed: loading || error != null ? null : _save,
          ),
        ],
      ),
      body: loading
          ? const Center(child: CircularProgressIndicator())
          : error != null
              ? Center(child: Text('❌ $error'))
              : ListView(
                  padding: const EdgeInsets.only(bottom: 32),
                  children: [
                    Padding(
                      padding: const EdgeInsets.all(16),
                      child: Text(tr(
                          'Änderungen wirken nach dem nächsten Serverstart.',
                          'Changes take effect after the next server start.')),
                    ),
                    for (final i in keys.keys) _row(i),
                  ],
                ),
    );
  }
}
