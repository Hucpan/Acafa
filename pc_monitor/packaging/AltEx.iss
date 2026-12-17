; Установщик AltEx (Inno Setup 6). Собирается из packaging\build.bat после PyInstaller.
#define AppName "AltEx"
; версию передаёт build.ps1 из leak_monitor/app_paths.py (APP_VERSION); здесь — запасная
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#define Src "..\dist\AltEx"

[Setup]
AppId={{6C1E2A9B-4F0D-4E7C-9B1A-A17E5C0D2E11}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=AltEx
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist\installer
OutputBaseFilename=AltEx-Setup-{#AppVersion}
SetupIconFile=..\assets\altex.ico
UninstallDisplayIcon={app}\AltEx.exe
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
hebrew.Demo=AltEx — הדגמה (סימולציה)
english.Demo=AltEx — demo (simulation)
russian.Demo=AltEx — демо (симуляция)
hebrew.Settings=AltEx — תיקיית הגדרות ויומנים
english.Settings=AltEx — settings and logs folder
russian.Settings=AltEx — папка настроек и журналов
hebrew.RunNow=הפעל את AltEx
english.RunNow=Run AltEx
russian.RunNow=Запустить AltEx

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "autostart"; Description: "{cm:AutoStart}"

[Dirs]
; настройки фирмы и журналы — общие для всех пользователей компьютера, с правом записи
Name: "{commonappdata}\{#AppName}"; Permissions: users-modify

[Files]
Source: "{#Src}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\AltEx.exe"
Name: "{group}\{cm:Demo}"; Filename: "{app}\AltEx.exe"; Parameters: "--demo"
Name: "{group}\{cm:Settings}"; Filename: "{commonappdata}\{#AppName}"
Name: "{group}\{cm:UninstallProgram,{#AppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\AltEx.exe"; Tasks: desktopicon
Name: "{commonstartup}\{#AppName}"; Filename: "{app}\AltEx.exe"; Tasks: autostart

[Run]
Filename: "{app}\AltEx.exe"; Description: "{cm:RunNow}"; Flags: nowait postinstall skipifsilent
; обновление из программы ставится тихо (/SILENT) — после него AltEx запускается сам, от имени пользователя
Filename: "{app}\AltEx.exe"; Flags: nowait runasoriginaluser; Check: WizardSilent

; Папку %ProgramData%\AltEx (настройки фирмы, журналы) при удалении не трогаем намеренно.

[Code]
{ Язык мастера установки становится языком программы — только при первой установке:
  если ui_settings.json уже есть (обновление), выбор пользователя не трогаем. }
procedure CurStepChanged(CurStep: TSetupStep);
var
  SettingsFile, Lang: String;
begin
  if CurStep = ssPostInstall then
  begin
    SettingsFile := ExpandConstant('{commonappdata}\AltEx\ui_settings.json');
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
