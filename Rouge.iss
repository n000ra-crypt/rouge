; Makes "Rouge Setup.exe" with Inno Setup 6 (after Rebuild.bat has made dist\Rouge.exe):  ISCC.exe Rouge.iss
#ifndef Exe
  #define Exe "dist\Rouge.exe"
#endif
#define Version GetStringFileInfo(Exe, "ProductVersion")

[Setup]
AppId={{CDAE5F60-F129-471E-90A1-722DB5BBCBA6}
AppName=Rouge
AppVersion={#Version}
AppPublisher=n000ra-crypt
AppPublisherURL=https://github.com/n000ra-crypt/rouge
VersionInfoVersion={#Version}
; no command windows anywhere: this is for people who don't expect them
; for this Windows account only, so no administrator question; Rouge keeps its library in its own folder
PrivilegesRequired=lowest
DefaultDirName={localappdata}\Programs\Rouge
DefaultGroupName=Rouge
DisableWelcomePage=no
DisableDirPage=no
UsePreviousAppDir=yes
InfoBeforeFile=installer.txt
AppMutex=Rouge-8642
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
ExtraDiskSpaceRequired=14000000000
SetupIconFile=icons\rouge.ico
UninstallDisplayIcon={app}\Rouge.exe
; Rouge's own look (the colours of ui.html)
WizardStyle=modern dark hidebevels
WizardBackColor=#0c0908
WizardImageFile=icons\setup_side.png
WizardImageBackColor=#0c0908
WizardSmallImageFile=icons\setup_small.png
WizardSmallImageBackColor=#0c0908
Compression=lzma2
SolidCompression=yes
OutputDir=dist
OutputBaseFilename=Rouge Setup

[Messages]
WelcomeLabel1=Welcome to Rouge
WelcomeLabel2=Your own search and picture viewer, on your own PC.%n%nSetup copies Rouge to a folder you choose and downloads what it needs to search by what is in a picture.
WizardInfoBefore=Before you start
InfoBeforeLabel=What Rouge needs, and what Setup downloads.
InfoBeforeClickLabel=Have a look, then click Next.
WizardSelectDir=Choose a folder
SelectDirDesc=Rouge keeps its library in here too, so pick a disk with room.
WizardSelectTasks=Shortcut
SelectTasksDesc=You find Rouge in the Start menu either way.
SelectTasksLabel2=
WizardReady=Ready to install
ReadyLabel1=
ReadyLabel2a=Click Install to begin, or Back to change something.
ReadyLabel2b=Click Install to begin, or Back to change something.
WizardInstalling=Installing
InstallingLabel=Copying Rouge to your PC.
FinishedHeadingLabel=Rouge is ready
FinishedLabel=Open it from the desktop or the Start menu. Its icon by the clock closes it again.
FinishedLabelNoIcons=Open Rouge.exe in the folder you chose. Its icon by the clock closes it again.
ClickFinish=

[Tasks]
Name: desktopicon; Description: "Put a Rouge icon on the desktop"

[Files]
Source: "{#Exe}"; DestDir: "{app}"; Flags: ignoreversion
; the picture reader borrows this part of the engine
Source: "viper_app.py"; DestDir: "{app}"; Flags: ignoreversion
Source: "name_finder.py"; DestDir: "{app}"; Flags: ignoreversion
Source: "search_words.py"; DestDir: "{app}"; Flags: ignoreversion
Source: "real_words.txt.gz"; DestDir: "{app}"; Flags: ignoreversion
#define Looks(str name) "Source: ""looks\" + name + """; DestDir: ""{app}\looks""; Flags: ignoreversion"
{#Looks("deep_store.py")}
{#Looks("faces.py")}
{#Looks("looks_index.py")}
{#Looks("looks_server.py")}
{#Looks("model_reader.py")}
{#Looks("picture_net.py")}
{#Looks("tagger.py")}
{#Looks("requirements.txt")}
{#Looks("README.md")}

[Icons]
Name: "{group}\Rouge"; Filename: "{app}\Rouge.exe"
Name: "{group}\Read new pictures"; Filename: "{app}\Rouge.exe"; Parameters: "--read-new-pictures"
Name: "{group}\Finish setting up picture search"; Filename: "{app}\Rouge.exe"; Parameters: "--get-picture-search"
Name: "{group}\Uninstall Rouge"; Filename: "{uninstallexe}"
Name: "{userdesktop}\Rouge"; Filename: "{app}\Rouge.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Rouge.exe"; Description: "Open Rouge"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; what Setup downloaded, and leftovers that can be made again
Type: filesandordirs; Name: "{app}\looks\python"
Type: filesandordirs; Name: "{app}\looks\model"
Type: filesandordirs; Name: "{app}\looks\reader_engine"
Type: filesandordirs; Name: "{app}\looks\__pycache__"
Type: files; Name: "{app}\looks\python.txt"
Type: files; Name: "{app}\looks\python.zip*"
Type: files; Name: "{app}\looks\setup.log"
Type: files; Name: "{app}\looks\running.lock"
Type: dirifempty; Name: "{app}\looks"
Type: dirifempty; Name: "{app}"

[Code]
function HasNvidia: Boolean;
begin
  Result := FileExists(ExpandConstant('{sys}\nvidia-smi.exe'));
end;

function InitializeSetup: Boolean;
begin
  Result := HasNvidia or (SuppressibleMsgBox('This PC has no NVIDIA graphics card (or its driver isn''t installed), and picture search needs one.' + #13#10#13#10 +
    'Rouge itself works without it: searching by name, studio and title, and the viewer. Install Rouge without picture search?',
    mbConfirmation, MB_YESNO, IDYES) = IDYES);
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var
  Existed: Boolean;
  Probe: String;
begin
  Result := True;
  if CurPageID <> wpSelectDir then
    exit;
  Existed := DirExists(WizardDirValue);
  Probe := AddBackslash(WizardDirValue) + 'rouge-write-test.tmp';
  Result := ForceDirectories(WizardDirValue) and SaveStringToFile(Probe, 'x', False);
  DeleteFile(Probe);
  if not Existed then
    RemoveDir(WizardDirValue);
  if not Result then
    MsgBox('Rouge keeps its library in its own folder, and Windows doesn''t let it write in this one. Please choose another folder.', mbError, MB_OK);
end;

const
  Black = $08090c;
  Bone = $dfe9f2;                          { these are blue-green-red }
  Dim = $99a5b3;
  Red = $2f13b8;
  Track = $20262c;
  Panel = $101116;

var
  SearchPage: TOutputProgressWizardPage;
  LaterButton: TNewButton;
  MainButton, InstallFill, SearchFill: TPanel;
  ProgressFile: String;

procedure LaterClick(Sender: TObject);
begin
  LaterButton.Enabled := False;
  SaveStringToFile(ProgressFile + '.stop', 'x', False);
end;

{ the first of these fonts this PC has; the page picks its font the same way }
function RougeFont(Light: Boolean): String;
begin
  if Light then begin
    Result := 'Segoe UI Light';
    if FontExists('Segoe UI Variable Display Light') then Result := 'Segoe UI Variable Display Light';
    if FontExists('Clash Display Extralight') then Result := 'Clash Display Extralight';
  end else begin
    Result := 'Segoe UI';
    if FontExists('Segoe UI Variable Display') then Result := 'Segoe UI Variable Display';
    if FontExists('Clash Display') then Result := 'Clash Display';
  end;
end;

function Block(Parent: TWinControl; Left, Top, Width, Height: Integer; Color: TColor): TPanel;
begin
  Result := TPanel.Create(WizardForm);
  Result.Parent := Parent;
  Result.BevelOuter := bvNone;
  Result.StyleElements := [];
  Result.ParentBackground := False;
  Result.Color := Color;
  Result.SetBounds(Left, Top, Width, Height);
end;

{ a flat red bar in the place of a standard one; gives back the part that grows }
function RedBar(Old: TNewProgressBar): TPanel;
var
  Behind: TPanel;
begin
  Behind := Block(Old.Parent, Old.Left, Old.Top, Old.Width, ScaleY(6), Track);
  Old.SetBounds(Old.Left, Old.Top, 0, 0);          { hiding it doesn't last: Setup shows it again }
  Result := Block(Behind, 0, 0, 0, Behind.Height, Red);
end;

procedure Fill(Bar: TPanel; Position, Max: Integer);
begin
  if Max > 0 then
    Bar.Width := Round(1.0 * Bar.Parent.ClientWidth * Position / Max);
end;

{ the red button lies on the standard one, which still answers the keyboard }
procedure MainClick(Sender: TObject);
begin
  if WizardForm.NextButton.Enabled then
    WizardForm.NextButton.OnClick(WizardForm.NextButton);
end;

procedure ShowMainButton;
var
  Text: String;
begin
  Text := WizardForm.NextButton.Caption;
  StringChangeEx(Text, '&', '', True);
  MainButton.Caption := Uppercase(Text);
  MainButton.Visible := WizardForm.NextButton.Visible;
end;

procedure Tint(Text: TNewStaticText; Color: TColor);
begin
  Text.StyleElements := [];
  Text.Color := Black;
  Text.Font.Color := Color;
end;

procedure Dress(Title: TNewStaticText; Size: Integer);
begin
  Tint(Title, Bone);
  Title.Font.Name := RougeFont(True);
  Title.Font.Style := [];
  Title.Font.Size := Size;
end;

procedure InitializeWizard;
var
  Text: String;
begin
  WizardForm.Font.Name := RougeFont(False);
  Dress(WizardForm.WelcomeLabel1, 26);
  Dress(WizardForm.FinishedHeadingLabel, 26);
  Dress(WizardForm.PageNameLabel, 18);
  WizardForm.PageNameLabel.SetBounds(WizardForm.PageDescriptionLabel.Left, ScaleY(4), WizardForm.PageNameLabel.Width, ScaleY(32));
  WizardForm.PageDescriptionLabel.Top := ScaleY(38);
  Tint(WizardForm.PageDescriptionLabel, Dim);
  Tint(WizardForm.WelcomeLabel2, Dim);
  Tint(WizardForm.FinishedLabel, Dim);
  Text := WizardForm.InfoBeforeMemo.Lines.Text;
  WizardForm.InfoBeforeMemo.UseRichEdit := False;  { the rich one keeps black letters }
  WizardForm.InfoBeforeMemo.Lines.Text := Text;
  WizardForm.InfoBeforeMemo.StyleElements := [seBorder];
  WizardForm.InfoBeforeMemo.Color := Panel;
  WizardForm.InfoBeforeMemo.Font.Color := Bone;
  WizardForm.BackButton.Left := WizardForm.BackButton.Left - ScaleX(8);
  MainButton := Block(WizardForm.NextButton.Parent, WizardForm.NextButton.Left, WizardForm.NextButton.Top,
    WizardForm.NextButton.Width, WizardForm.NextButton.Height, Red);
  MainButton.Anchors := WizardForm.NextButton.Anchors;
  MainButton.Font.Name := RougeFont(False);
  MainButton.Font.Style := [fsBold];
  MainButton.Font.Color := clWhite;
  MainButton.OnClick := @MainClick;
  InstallFill := RedBar(WizardForm.ProgressGauge);
  SearchPage := CreateOutputProgressPage('Setting up picture search', 'Setup is downloading what Rouge needs to search by what is in a picture (about 7.5 GB).');
  LaterButton := TNewButton.Create(SearchPage);
  LaterButton.Parent := SearchPage.Surface;
  LaterButton.Caption := 'Finish &later';
  LaterButton.Width := ScaleX(100);
  LaterButton.Height := WizardForm.NextButton.Height;
  LaterButton.Top := ScaleY(90);
  LaterButton.OnClick := @LaterClick;
  SearchFill := RedBar(SearchPage.ProgressBar);
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  ShowMainButton;
end;

procedure CurInstallProgressChanged(CurProgress, MaxProgress: Integer);
begin
  Fill(InstallFill, CurProgress, MaxProgress);
end;

{ Rouge.exe does the work without a window and writes how far it is in a small file; this shows it }
function GetPictureSearch(var Text: String): Boolean;
var
  Lines: TArrayOfString;
  Code, Space, Share, Missing: Integer;
  Word: String;
begin
  Result := False;
  Text := 'Picture search couldn''t be set up.';
  ProgressFile := ExpandConstant('{tmp}\search.txt');
  SearchPage.SetText('Starting...', '');
  SearchPage.SetProgress(0, 1000);
  SearchPage.Show;
  ShowMainButton;
  try
    if not Exec(ExpandConstant('{app}\Rouge.exe'), '--get-picture-search --progress "' + ProgressFile + '"', ExpandConstant('{app}'),
        SW_SHOWNORMAL, ewNoWait, Code) then
      exit;
    Missing := 0;
    while Missing < 150 do begin           { 30 seconds without a sign of life: it is gone }
      if CheckForMutexes('RougeSearchSetup') then
        Missing := 0
      else
        Missing := Missing + 1;
      if LoadStringsFromFile(ProgressFile, Lines) and (GetArrayLength(Lines) > 0) then begin
        Space := Pos(' ', Lines[0]);
        Word := Copy(Lines[0], 1, Space - 1);
        Text := Copy(Lines[0], Space + 1, Length(Lines[0]));
        if (Word = 'done') or (Word = 'failed') then begin
          Result := Word = 'done';
          exit;
        end;
        Share := StrToIntDef(Word, -1);
        SearchPage.SetText(Text, '');
        if Share >= 0 then begin
          Fill(SearchFill, Share, 1000);
          SearchPage.SetProgress(Share, 1000);
        end;
      end;
      Sleep(200);
    end;
    Text := 'Picture search stopped unexpectedly.';
  finally
    SearchPage.Hide;
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Text: String;
begin
  if (CurStep = ssPostInstall) and HasNvidia and not GetPictureSearch(Text) then
    SuppressibleMsgBox('Rouge is installed, but picture search isn''t finished yet.' + #13#10#13#10 + Text + #13#10#13#10 +
      'To carry on, choose "Finish setting up picture search" in the Start menu.', mbInformation, MB_OK, IDOK);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  App: String;
begin
  if CurUninstallStep <> usUninstall then
    exit;
  App := ExpandConstant('{app}\');
  if SuppressibleMsgBox('Also delete your Rouge library, favourites and history?' + #13#10#13#10 +
      'Choose No to keep them in ' + App + ' for next time.', mbConfirmation, MB_YESNO or MB_DEFBUTTON2, IDNO) <> IDYES then
    exit;
  { only what Rouge itself made: the folder may hold other things too }
  DelTree(App + 'index.db*', False, True, False);
  DelTree(App + 'cache', True, True, True);
  DelTree(App + 'Favourites backup', True, True, True);
  DelTree(App + 'throttle.log*', False, True, False);
  DeleteFile(App + 'crawl_position.json');
  DeleteFile(App + 'password.json');
  DelTree(App + 'looks\looks.db*', False, True, False);
  DelTree(App + 'looks\deep.db*', False, True, False);
  DelTree(App + 'looks\*.log', False, True, False);
end;
