; Merope_Setup.exe: Windows installer (Inno Setup 6).
; Build: ISCC /DVersion=1.2.0 /DSrc=<folder holding the assembled Merope files> packaging\Merope.iss
; Installs per user into %LOCALAPPDATA%\Merope (no admin; Merope writes its data folder next to itself).
; Python, packages and voice are set up by Merope.exe's setup window on first launch (no console), as with the zip.

#ifndef Version
  #define Version "0.0.0"
#endif
#ifndef Src
  #define Src "..\..\dist\Merope"
#endif

[Setup]
AppId={{6B1E3C2A-8F4D-4C7E-9A51-3D2F7E0B9C14}
AppName=Merope
AppVersion={#Version}
AppPublisher=Merope
DefaultDirName={localappdata}\Merope
DisableDirPage=auto
DefaultGroupName=Merope
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\..\dist
OutputBaseFilename=Merope_Setup
SetupIconFile=..\merope\assets\merope.ico
UninstallDisplayIcon={app}\Merope.exe
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"

[InstallDelete]
; Program code only, so every install gets a clean copy: no stale modules from older versions, and an old folder
; named "Merope" (capital M) can't survive. Windows keeps an existing folder's case when files are copied into it,
; and Python then can't import `merope`. data\, models\, .venv\, config.json and secrets.bin are never touched.
Type: filesandordirs; Name: "{app}\merope"
Type: filesandordirs; Name: "{app}\scripts"
Type: filesandordirs; Name: "{app}\docs"

[Files]
Source: "{#Src}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{userprograms}\Merope"; Filename: "{app}\Merope.exe"; WorkingDir: "{app}"
Name: "{userdesktop}\Merope"; Filename: "{app}\Merope.exe"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\README-FIRST.txt"; Description: "Read the first-run notes"; Flags: postinstall shellexec skipifsilent unchecked
Filename: "{app}\Merope.exe"; Description: "Start Merope now (a setup window gets her ready, 10-20 min)"; Flags: postinstall nowait skipifsilent

[UninstallDelete]
; Only what first-run setup creates; the data folder (memory, chats, settings) is left unless the user deletes it.
Type: filesandordirs; Name: "{app}\.venv"
Type: filesandordirs; Name: "{app}\models"
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\bin"

[Code]
// What's on this computer already, told plainly before anything is copied.
const
  PS = '{sys}\WindowsPowerShell\v1.0\powershell.exe';
  FIND = '$p = Get-CimInstance Win32_Process | Where-Object { $_.Name -like ''python*'' -and $_.CommandLine -match ''merope\.(main|fx)'' }; ';

function InstalledVersion(Dir: String): String;
var
  Lines: TArrayOfString;
  I: Integer;
  S: String;
begin
  Result := '';
  if not DirExists(Dir + '\merope') then exit;
  Result := 'an earlier version';
  // VERSION is the source of truth; older copies only carry it in CHANGELOG.md's newest heading
  if LoadStringsFromFile(Dir + '\VERSION', Lines) and (GetArrayLength(Lines) > 0) and (Trim(Lines[0]) <> '') then
  begin
    Result := 'v' + Trim(Lines[0]);
    exit;
  end;
  if LoadStringsFromFile(Dir + '\CHANGELOG.md', Lines) then
    for I := 0 to GetArrayLength(Lines) - 1 do
    begin
      S := Lines[I];
      if Copy(S, 1, 4) = '## v' then
      begin
        S := Copy(S, 4, 20);
        if Pos(' ', S) > 0 then S := Copy(S, 1, Pos(' ', S) - 1);
        Result := S;
        exit;
      end;
    end;
end;

function VerNum(S: String): Integer;
var
  Parts: array[0..2] of Integer;
  I, N: Integer;
  C: String;
begin
  Result := 0;
  if (Length(S) < 2) or (S[1] <> 'v') then exit;
  Parts[0] := 0; Parts[1] := 0; Parts[2] := 0;
  N := 0;
  for I := 2 to Length(S) do
  begin
    C := Copy(S, I, 1);
    if C = '.' then begin
      if N < 2 then N := N + 1;
    end else if (C >= '0') and (C <= '9') then
      Parts[N] := Parts[N] * 10 + Ord(S[I]) - Ord('0');
  end;
  Result := Parts[0] * 1000000 + Parts[1] * 1000 + Parts[2];
end;

function RunPS(Cmd: String): Integer;
var
  Code: Integer;
begin
  if not Exec(ExpandConstant(PS), '-NoProfile -NonInteractive -WindowStyle Hidden -Command "' + Cmd + '"', '',
              SW_HIDE, ewWaitUntilTerminated, Code) then Code := -1;
  Result := Code;
end;

function InitializeSetup(): Boolean;
var
  Dir, Old, New, Dev, Note: String;
begin
  Result := True;
  if WizardSilent then exit;
  Dir := ExpandConstant('{localappdata}\Merope');
  New := 'v{#Version}';
  Old := InstalledVersion(Dir);
  Note := '';
  Dev := ExpandConstant('{%USERPROFILE}') + '\rea-heyclicky\merope';
  if FileExists(Dev + '\merope\main.py') then
    Note := #13#10#13#10 + 'You also have a source copy of Merope in ' + Dev + '. The Start menu and desktop ' +
            'shortcuts will open the installed copy in ' + Dir + '.';

  if Old = '' then
  begin
    if Note <> '' then
      Result := MsgBox('Installing Merope ' + New + ' (fresh install).' + Note, mbInformation, MB_OKCANCEL) = IDOK;
  end
  else if VerNum(Old) = VerNum(New) then
    Result := MsgBox('Merope ' + New + ' is already installed and up to date.' + #13#10#13#10 +
                     'Repair it? This reinstalls the program files; your settings, memory and chats are kept.' + Note,
                     mbConfirmation, MB_YESNO) = IDYES
  else if VerNum(Old) < VerNum(New) then
    Result := MsgBox('Updating Merope ' + Old + ' -> ' + New + '.' + #13#10#13#10 +
                     'Your settings, memory and chats are kept.' + Note, mbInformation, MB_OKCANCEL) = IDOK
  else
    Result := MsgBox('A newer Merope (' + Old + ') is already installed. Installing ' + New + ' would go back to an ' +
                     'older version.' + #13#10#13#10 + 'Install the older version anyway?' + Note,
                     mbError, MB_YESNO or MB_DEFBUTTON2) = IDYES;
  if not Result then exit;

  // two copies fight over the push-to-talk key, the microphone and the overlay
  if RunPS(FIND + 'if ($p) { exit 3 }; exit 0') = 3 then
  begin
    if MsgBox('Merope is running right now. Close it so the install can go ahead?' + #13#10#13#10 +
              'It starts again by itself when the install is done.', mbConfirmation, MB_YESNO) = IDYES then
      RunPS(FIND + '$p | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }; exit 0')
    else
      Result := False;
  end;
end;

// Installing over a copy that's already set up: Merope.exe skips its setup window when .venv exists, so packages
// added by this version (requirements.txt) are installed here. uv is quick when nothing changed.
procedure CurStepChanged(CurStep: TSetupStep);
var
  App, Py, Uv: String;
  Code: Integer;
begin
  if CurStep <> ssPostInstall then exit;
  App := ExpandConstant('{app}');
  Py := App + '\.venv\Scripts\python.exe';
  if not FileExists(Py) then exit;      // fresh install: Merope.exe's setup window does it all
  WizardForm.StatusLabel.Caption := 'Updating Merope''s Python packages...';
  Uv := App + '\bin\uv.exe';
  Code := 0;
  if FileExists(Uv) then
    Exec(Uv, 'pip install --python "' + Py + '" -r requirements.txt', App, SW_HIDE, ewWaitUntilTerminated, Code)
  else
    Exec(Py, '-m pip install -q -r requirements.txt', App, SW_HIDE, ewWaitUntilTerminated, Code);
  if Code <> 0 then
    Log('package update exit code ' + IntToStr(Code) + '; the updater retries on the next update');
end;
