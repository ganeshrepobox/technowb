; technowb installer -- Inno Setup
;
; Built by build_tools/build.py --installer, which passes the version:
;   iscc /DMyAppVersion=0.1.0 build_tools/installer.iss
;
; NFR-501. The single most important thing this script does is put the
; program under Program Files and the DATA under ProgramData. The
; predecessor shipped its live state inside the install directory, which
; meant it needed write access under Program Files and destroyed the
; customer's configuration on every reinstall (defect D13, FR-1300).

#ifndef MyAppVersion
  #define MyAppVersion "0.0.0-dev"
#endif

#define MyAppName "technowb"
#define MyAppPublisher "Techno Scale Weighing Solutions"
#define MyAppExeName "technowb.exe"

[Setup]
AppId={{8E3C1F42-6B5A-4D21-9F7C-TECHNOWB0001}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
OutputDir=..\dist
OutputBaseFilename=technowb-setup-{#MyAppVersion}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesInstallIn64BitMode=x64compatible
ArchitecturesAllowed=x64compatible

; Per-machine. A weighbridge cabin is a shared workstation -- a per-user
; install would silently split the ticket series between operator logins.
PrivilegesRequired=admin

; Keep customer data on uninstall. Their weighment history is a legal record;
; removing the software must never remove it.
UninstallDisplayName={#MyAppName} {#MyAppVersion}
UninstallDisplayIcon={app}\{#MyAppExeName}

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"

[Files]
Source: "..\dist\technowb\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
; NOTE: docs\ is deliberately NOT shipped, and must not be added back.
;
; It used to be. `docs\` is the engineering specification -- the
; requirements, the defect register, the tech-stack rationale -- and it
; includes AS-IS-BEHAVIOUR.md, which quotes the predecessor's live
; configuration verbatim, camera password included. Every customer's install
; carried another site's RTSP credentials in a text file under Program
; Files. That is defect D14 shipped on a disc.
;
; Customers need a user manual. That is a different document, written for
; them, and it belongs here when it exists. The third-party notices
; (NFR-503) already travel in the bundle root.

[Dirs]
; FR-1300: mutable state, outside the install directory, writable by the
; operators who run the application. Without the explicit permission below,
; a standard user cannot save a ticket.
Name: "{commonappdata}\{#MyAppName}";          Permissions: users-modify
Name: "{commonappdata}\{#MyAppName}\photos";   Permissions: users-modify
Name: "{commonappdata}\{#MyAppName}\tickets";  Permissions: users-modify
Name: "{commonappdata}\{#MyAppName}\backups";  Permissions: users-modify
Name: "{commonappdata}\{#MyAppName}\exports";  Permissions: users-modify
Name: "{commonappdata}\{#MyAppName}\logs";     Permissions: users-modify
Name: "{commonappdata}\{#MyAppName}\licence";  Permissions: users-modify

[Icons]
Name: "{group}\{#MyAppName}";       Filename: "{app}\{#MyAppExeName}"
Name: "{group}\Uninstall {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
; The --check verification is NOT here. A [Run] entry waits for the process
; but discards its exit code, so this section could only ever have *run* the
; check, never acted on the result -- which looks like a gate and is not
; one. It is in [Code] below, where the exit code can be read.
Filename: "{app}\{#MyAppExeName}"; Description: "Launch {#MyAppName}"; \
  Flags: nowait postinstall skipifsilent

[Code]
{ NFR-502: an upgrade must preserve all data, settings and licence.

  Schema migrations run from inside the application at startup, not from
  here -- a migration needs the application's own Alembic configuration and
  must be able to back out cleanly. The installer's job is only to ensure
  the data tree survives, which it does by never touching ProgramData. }

function InitializeSetup(): Boolean;
var
  PreviousVersion: String;
begin
  Result := True;
  if RegQueryStringValue(HKLM, 'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\{#emit SetupSetting("AppId")}_is1',
                         'DisplayVersion', PreviousVersion) then
  begin
    Log('Upgrading technowb from ' + PreviousVersion + ' to {#MyAppVersion}');
    { Customer data in ProgramData is deliberately left untouched. }
  end;
end;

{ Defect D30. The predecessor shipped a build whose Reports window failed
  while the rest of the application worked, because a dependency was missing
  from the bundle and nothing checked.

  `--check` imports every required dependency and exits non-zero if one is
  absent. Running it HERE rather than in [Run] is the whole point: a [Run]
  entry waits for the process and then throws its exit code away, so it can
  report nothing. This reads the code and tells the installer who is
  standing at the machine, while they can still do something about it. }

procedure VerifyInstallation();
var
  ResultCode: Integer;
  LogPath: String;
begin
  if not Exec(ExpandConstant('{app}\{#MyAppExeName}'), '--check', '',
              SW_HIDE, ewWaitUntilTerminated, ResultCode) then
  begin
    MsgBox('technowb was installed, but the verification step could not be '
           + 'run. Start technowb to see whether it works; if it does not, '
           + 'contact support.', mbError, MB_OK);
    Exit;
  end;

  if ResultCode <> 0 then
  begin
    LogPath := ExpandConstant('{commonappdata}\{#MyAppName}\logs\technowb.log');
    MsgBox('technowb was installed, but it FAILED its own verification '
           + '(code ' + IntToStr(ResultCode) + ').'#13#10#13#10
           + 'This build is missing a component and some features will not '
           + 'work. Do not use it for live weighments. Send this file to '
           + 'support:'#13#10#13#10 + LogPath,
           mbCriticalError, MB_OK);
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
    VerifyInstallation();
end;
