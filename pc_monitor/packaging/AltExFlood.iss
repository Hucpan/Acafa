; Установщик AltExFlood (Inno Setup 6). Собирается из packaging\build.bat после PyInstaller.
#define AppName "AltExFlood"
; версию передаёт build.ps1 из leak_monitor/app_paths.py (APP_VERSION); здесь — запасная
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#define Src "..\dist\AltExFlood"

[Setup]
; новый AppId: AltExFlood — отдельная программа; старую AltEx удаляют вручную, настройки она переносит сама
AppId={{48E28582-CF0F-4C3E-9BE3-7117A4C7F2D1}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
; AltEx — фирма, AltExFlood — её программа протечек
AppPublisher=AltEx
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist\installer
OutputBaseFilename=AltExFlood-Setup-{#AppVersion}
SetupIconFile=..\assets\altexflood.ico
UninstallDisplayIcon={app}\AltExFlood.exe
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
; окно выбора языка установки показываем всегда
ShowLanguageDialog=yes
CloseApplications=yes

[Languages]
Name: "hebrew"; MessagesFile: "compiler:Languages\Hebrew.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"

[CustomMessages]
hebrew.AutoStart=הפעלה אוטומטית עם הפעלת Windows
english.AutoStart=Start automatically with Windows
russian.AutoStart=Запускать автоматически вместе с Windows
hebrew.Demo=AltExFlood — הדגמה (סימולציה)
english.Demo=AltExFlood — demo (simulation)
russian.Demo=AltExFlood — демо (симуляция)
hebrew.Settings=AltExFlood — תיקיית הגדרות ויומנים
english.Settings=AltExFlood — settings and logs folder
russian.Settings=AltExFlood — папка настроек и журналов
hebrew.RunNow=הפעל את AltExFlood
english.RunNow=Run AltExFlood
russian.RunNow=Запустить AltExFlood

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "autostart"; Description: "{cm:AutoStart}"

[Dirs]
; настройки фирмы и журналы — общие для всех пользователей компьютера, с правом записи
Name: "{commonappdata}\{#AppName}"; Permissions: users-modify

[Files]
Source: "{#Src}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\AltExFlood.exe"
Name: "{group}\{cm:Demo}"; Filename: "{app}\AltExFlood.exe"; Parameters: "--demo"
Name: "{group}\{cm:Settings}"; Filename: "{commonappdata}\{#AppName}"
Name: "{group}\{cm:UninstallProgram,{#AppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\AltExFlood.exe"; Tasks: desktopicon
Name: "{commonstartup}\{#AppName}"; Filename: "{app}\AltExFlood.exe"; Tasks: autostart

[Run]
Filename: "{app}\AltExFlood.exe"; Description: "{cm:RunNow}"; Flags: nowait postinstall skipifsilent
; обновление из программы ставится тихо (/SILENT) — после него AltExFlood запускается сам, от имени пользователя
Filename: "{app}\AltExFlood.exe"; Flags: nowait runasoriginaluser; Check: WizardSilent

; Папку %ProgramData%\AltExFlood (настройки фирмы, журналы) при удалении не трогаем намеренно.

[Code]
{ Язык мастера установки становится языком программы — только при первой установке:
  если ui_settings.json уже есть (обновление), выбор пользователя не трогаем. }
procedure CurStepChanged(CurStep: TSetupStep);
var
  SettingsFile, Lang: String;
begin
  if CurStep = ssPostInstall then
  begin
    SettingsFile := ExpandConstant('{commonappdata}\AltExFlood\ui_settings.json');
    if not FileExists(SettingsFile) then
    begin
      if ActiveLanguage = 'russian' then
        Lang := 'ru'
      else if ActiveLanguage = 'english' then
        Lang := 'en'
      else
        Lang := 'he';
      SaveStringToFile(SettingsFile, '{"language": "' + Lang + '"}', False);
    end;
  end;
end;
