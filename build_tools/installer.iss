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
Source: "..\docs\*"; DestDir: "{app}\docs"; Flags: ignoreversion recursesubdirs skipifsourcedoesntexist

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
; Verify the packaged build before the user sees it. --check imports every
; pinned dependency and exits non-zero on a missing one -- the specific
; failure mode that shipped as defect D30.
Filename: "{app}\{#MyAppExeName}"; Parameters: "--check"; \
  StatusMsg: "Verifying the installation..."; Flags: runhidden waituntilterminated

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
