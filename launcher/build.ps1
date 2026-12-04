# Builds Merope.exe (the launcher) into the project root with the .NET Framework compiler that ships with Windows.
$root = Split-Path $PSScriptRoot -Parent
$csc = "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
& $csc /nologo /target:winexe /optimize+ "/out:$root\Merope.exe" "/win32icon:$root\merope\assets\merope.ico" `
    /reference:System.Management.dll /reference:System.Windows.Forms.dll /reference:System.Drawing.dll "$PSScriptRoot\Merope.cs"
if ($LASTEXITCODE -eq 0) { "Built $root\Merope.exe" }
