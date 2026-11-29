using System;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Windows.Forms;

namespace StudyStudioNeoLauncher
{
    internal static class Program
    {
        [STAThread]
        private static int Main(string[] args)
        {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);

            string baseDir = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\', '/');
            string appPy = Path.Combine(baseDir, "app.py");
            if (!File.Exists(appPy))
            {
                MessageBox.Show(
                    "未在当前目录找到 app.py，请确认未单独移动启动程序：\n" + baseDir,
                    "超星学习通【破解版】 - 启动失败",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Error
                );
                return 1;
            }

            string runtimePythonW = Path.Combine(baseDir, "runtime", "pythonw.exe");
            string pythonExe = File.Exists(runtimePythonW) ? runtimePythonW : FindInPath("pythonw.exe");
            if (string.IsNullOrEmpty(pythonExe))
            {
                MessageBox.Show(
                    "未检测到独立运行环境 runtime\\pythonw.exe，且系统 PATH 中也未找到 Python。\n\n" +
                    "请先运行【一键构建独立环境.bat】恢复 runtime 目录。",
                    "超星学习通【破解版】 - 缺少运行环境",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Warning
                );
                return 1;
            }

            var sb = new StringBuilder();
            sb.Append(QuoteArg(appPy));
            foreach (string arg in args)
            {
                sb.Append(' ');
                sb.Append(QuoteArg(arg));
            }

            try
            {
                var psi = new ProcessStartInfo
                {
                    FileName = pythonExe,
                    Arguments = sb.ToString(),
                    WorkingDirectory = baseDir,
                    UseShellExecute = false,
                    CreateNoWindow = true,
                };
                psi.EnvironmentVariables["PYTHONUTF8"] = "1";
                psi.EnvironmentVariables["PYTHONDONTWRITEBYTECODE"] = "1";

                Process.Start(psi);
                return 0;
            }
            catch (Exception ex)
            {
                MessageBox.Show(
                    "启动超星学习通【破解版】失败：\n\n" + ex.Message,
                    "超星学习通【破解版】 - 启动异常",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Error
                );
                return 1;
            }
        }

        private static string QuoteArg(string arg)
        {
            if (string.IsNullOrEmpty(arg))
                return "\"\"";
            if (arg.IndexOfAny(new[] { ' ', '\t', '\n', '\v', '"' }) == -1)
                return arg;
            return "\"" + arg.Replace("\\", "\\\\").Replace("\"", "\\\"") + "\"";
        }

        private static string FindInPath(string fileName)
        {
            string pathEnv = Environment.GetEnvironmentVariable("PATH") ?? string.Empty;
            foreach (string dir in pathEnv.Split(Path.PathSeparator))
            {
                if (string.IsNullOrWhiteSpace(dir)) continue;
                try
                {
                    string candidate = Path.Combine(dir.Trim(), fileName);
                    if (File.Exists(candidate)) return candidate;
                }
                catch { }
            }
            return null;
        }
    }
}
