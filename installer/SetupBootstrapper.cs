using System;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

namespace StudyStudioNeoSetup
{
    internal static class Program
    {
        [STAThread]
        private static int Main()
        {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            using (var form = new SetupForm())
            {
                Application.Run(form);
                return form.ExitCode;
            }
        }
    }

    internal sealed class SetupForm : Form
    {
        private const string AppName = "超星学习通【破解版】";
        private const string DefaultFolderName = "xuexitong cracked";
        private const string MainExeName = "xuexitong cracked.exe";
        private const string UpgradeCode = "{8E4C7A2D-5B91-4F36-9A2E-6D81C3E4B7F2}";
        private const string RegKeyPath = @"Software\StudyStudioNeo\Xuexitong";

        // 由打包脚本编译时替换为实际版本号
        private static readonly string AppVersion = GetEmbeddedText("version.txt", "2.0.0");
        private static readonly string EmbeddedProductCode = GetEmbeddedText("productcode.txt", "");

        public int ExitCode { get; private set; }

        private readonly bool _isDark;
        private readonly float _dpi;

        // 主题色板
        private readonly Color _bgColor;
        private readonly Color _cardColor;
        private readonly Color _borderColor;
        private readonly Color _textPrimary;
        private readonly Color _textSecondary;
        private readonly Color _inputBg;
        private readonly Color _accent;
        private readonly Color _accentHover;
        private readonly Color _secondaryBg;
        private readonly Color _secondaryHover;
        private readonly Color _dangerColor;

        private Image _logoImg;
        private string _existingProductCode;
        private bool _isSameVersionInstalled;
        private bool _isUpgrade;

        // 布局容器
        private Panel _headerPanel;
        private Panel _readyPanel;
        private Panel _progressPanel;
        private Panel _donePanel;
        private Panel _footerPanel;

        // 控件
        private Label _lblSubtitle;
        private TextBox _txtPath;
        private Label _lblSpace;
        private CheckBox _chkDesktopShortcut;
        private Label _lblStatus;
        private ModernProgressBar _progressBar;
        private Label _lblPercent;
        private Label _lblDoneTitle;
        private Label _lblDoneDetail;
        private CheckBox _chkLaunch;
        private ModernButton _btnPrimary;
        private ModernButton _btnCancel;
        private ModernButton _btnUninstall;

        private volatile bool _isBusy;
        private volatile bool _cancelRequested;
        private bool _createDesktopShortcut = true;
        private readonly object _progressLock = new object();
        private long _progressTotal = 100;
        private long _progressCurrent = 0;
        private int _progressDirection = 0;
        private long _progressStep = 0;
        private bool _enableActionData = false;
        private double _phaseStart = 8.0;
        private double _phaseEnd = 18.0;
        private int _execPassCount = 0;
        private double _targetProgress = 0.0;
        private double _displayProgress = 0.0;
        private bool _finishingSuccess = false;
        private bool _pendingIsUninstall = false;
        private System.Windows.Forms.Timer _animTimer;
        private string _lastMsiError = "";
        private string _installedDir = "";

        public SetupForm()
        {
            _isDark = IsSystemDarkMode();
            using (var g = Graphics.FromHwnd(IntPtr.Zero))
            {
                _dpi = g.DpiX / 96.0f;
            }
            if (_dpi < 1.0f) _dpi = 1.0f;

            if (_isDark)
            {
                _bgColor = Color.FromArgb(15, 23, 42);
                _cardColor = Color.FromArgb(30, 41, 59);
                _borderColor = Color.FromArgb(51, 65, 85);
                _textPrimary = Color.FromArgb(248, 250, 252);
                _textSecondary = Color.FromArgb(148, 163, 184);
                _inputBg = Color.FromArgb(15, 23, 42);
                _accent = Color.FromArgb(14, 165, 233);
                _accentHover = Color.FromArgb(56, 189, 248);
                _secondaryBg = Color.FromArgb(51, 65, 85);
                _secondaryHover = Color.FromArgb(71, 85, 105);
                _dangerColor = Color.FromArgb(248, 113, 113);
            }
            else
            {
                _bgColor = Color.FromArgb(248, 250, 252);
                _cardColor = Color.White;
                _borderColor = Color.FromArgb(226, 232, 240);
                _textPrimary = Color.FromArgb(15, 23, 42);
                _textSecondary = Color.FromArgb(100, 116, 139);
                _inputBg = Color.White;
                _accent = Color.FromArgb(2, 132, 199);
                _accentHover = Color.FromArgb(3, 105, 161);
                _secondaryBg = Color.FromArgb(241, 245, 249);
                _secondaryHover = Color.FromArgb(226, 232, 240);
                _dangerColor = Color.FromArgb(220, 38, 38);
            }

            DetectExistingInstallation();
            LoadLogoResource();
            InitializeUi();
        }

        private int S(int px)
        {
            return (int)Math.Round(px * _dpi);
        }

        protected override void OnHandleCreated(EventArgs e)
        {
            base.OnHandleCreated(e);
            ApplyDarkTitleBar(Handle, _isDark);
        }

        protected override void OnFormClosing(FormClosingEventArgs e)
        {
            if (_isBusy)
            {
                e.Cancel = true;
                RequestCancel();
                return;
            }
            base.OnFormClosing(e);
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing)
            {
                if (_animTimer != null)
                {
                    _animTimer.Stop();
                    _animTimer.Dispose();
                    _animTimer = null;
                }
                if (_logoImg != null)
                {
                    _logoImg.Dispose();
                    _logoImg = null;
                }
            }
            base.Dispose(disposing);
        }

        private void DetectExistingInstallation()
        {
            var sb = new StringBuilder(64);
            uint res = NativeMethods.MsiEnumRelatedProductsW(UpgradeCode, 0, 0, sb);
            if (res == 0 && sb.Length > 0)
            {
                _existingProductCode = sb.ToString();
                _isSameVersionInstalled = !string.IsNullOrEmpty(EmbeddedProductCode) &&
                    string.Equals(_existingProductCode, EmbeddedProductCode, StringComparison.OrdinalIgnoreCase);
                _isUpgrade = !_isSameVersionInstalled;
            }
        }

        private string GetDefaultInstallPath()
        {
            try
            {
                using (var key = RegistryKey.OpenBaseKey(RegistryHive.LocalMachine, RegistryView.Registry64)
                    .OpenSubKey(RegKeyPath, false))
                {
                    if (key != null)
                    {
                        string prev = key.GetValue("InstallDir") as string;
                        if (!string.IsNullOrWhiteSpace(prev))
                        {
                            return prev.TrimEnd('\\') + "\\";
                        }
                    }
                }
            }
            catch { }

            string pf = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles);
            return Path.Combine(pf, DefaultFolderName) + "\\";
        }

        private void LoadLogoResource()
        {
            try
            {
                using (Stream s = Assembly.GetExecutingAssembly().GetManifestResourceStream("logo.png"))
                {
                    if (s != null)
                    {
                        _logoImg = Image.FromStream(s);
                    }
                }
            }
            catch { }

            try
            {
                Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
            }
            catch { }
        }

        private void InitializeUi()
        {
            AutoScaleMode = AutoScaleMode.None;
            Text = AppName + " 安装程序";
            ClientSize = new Size(S(540), S(356));
            FormBorderStyle = FormBorderStyle.FixedSingle;
            MaximizeBox = false;
            StartPosition = FormStartPosition.CenterScreen;
            BackColor = _bgColor;
            ForeColor = _textPrimary;
            Font = new Font("Microsoft YaHei UI", 9.5f, FontStyle.Regular, GraphicsUnit.Point);

            // --- 顶部 Header ---
            _headerPanel = new Panel
            {
                Bounds = new Rectangle(0, 0, S(540), S(104)),
                BackColor = _cardColor
            };
            _headerPanel.Paint += delegate(object sender, PaintEventArgs e)
            {
                e.Graphics.SmoothingMode = SmoothingMode.HighQuality;
                e.Graphics.InterpolationMode = InterpolationMode.HighQualityBicubic;
                if (_logoImg != null)
                {
                    e.Graphics.DrawImage(_logoImg, new Rectangle(S(26), S(20), S(64), S(64)));
                }
                using (var pen = new Pen(_borderColor, 1))
                {
                    e.Graphics.DrawLine(pen, 0, _headerPanel.Height - 1, _headerPanel.Width, _headerPanel.Height - 1);
                }
            };

            var lblTitle = new Label
            {
                Text = AppName,
                Font = new Font("Microsoft YaHei UI", 14.5f, FontStyle.Bold, GraphicsUnit.Point),
                ForeColor = _textPrimary,
                BackColor = Color.Transparent,
                Location = new Point(S(106), S(20)),
                Size = new Size(S(410), S(36)),
                AutoEllipsis = true
            };

            string subText = "版本 v" + AppVersion + "  ·  64 位独立运行环境";
            if (_isSameVersionInstalled)
                subText = "版本 v" + AppVersion + "  ·  本机已安装此版本，可修复重装或卸载";
            else if (_isUpgrade)
                subText = "版本 v" + AppVersion + "  ·  检测到旧版本，升级将自动保留配置与缓存";

            _lblSubtitle = new Label
            {
                Text = subText,
                Font = new Font("Microsoft YaHei UI", 9f, FontStyle.Regular, GraphicsUnit.Point),
                ForeColor = _textSecondary,
                BackColor = Color.Transparent,
                Location = new Point(S(108), S(58)),
                Size = new Size(S(410), S(28)),
                AutoEllipsis = true
            };

            _headerPanel.Controls.Add(lblTitle);
            _headerPanel.Controls.Add(_lblSubtitle);
            Controls.Add(_headerPanel);

            // --- 底部 Footer ---
            _footerPanel = new Panel
            {
                Bounds = new Rectangle(0, S(288), S(540), S(68)),
                BackColor = _cardColor
            };
            _footerPanel.Paint += delegate(object sender, PaintEventArgs e)
            {
                using (var pen = new Pen(_borderColor, 1))
                {
                    e.Graphics.DrawLine(pen, 0, 0, _footerPanel.Width, 0);
                }
            };

            if (!string.IsNullOrEmpty(_existingProductCode))
            {
                _btnUninstall = new ModernButton
                {
                    Text = "卸载现有版本",
                    Bounds = new Rectangle(S(26), S(17), S(112), S(34)),
                    CornerRadius = S(6),
                    FillColor = _secondaryBg,
                    HoverColor = _secondaryHover,
                    ForeColor = _dangerColor,
                    BorderColor = _borderColor,
                    Font = new Font("Microsoft YaHei UI", 9f, FontStyle.Regular, GraphicsUnit.Point)
                };
                _btnUninstall.Click += OnUninstallClick;
                _footerPanel.Controls.Add(_btnUninstall);
            }

            _btnCancel = new ModernButton
            {
                Text = "取消",
                Bounds = new Rectangle(S(316), S(17), S(88), S(34)),
                CornerRadius = S(6),
                FillColor = _secondaryBg,
                HoverColor = _secondaryHover,
                ForeColor = _textPrimary,
                BorderColor = _borderColor
            };
            _btnCancel.Click += OnCancelClick;

            _btnPrimary = new ModernButton
            {
                Text = _isSameVersionInstalled ? "重新安装" : (_isUpgrade ? "立即升级" : "立即安装"),
                Bounds = new Rectangle(S(414), S(17), S(100), S(34)),
                CornerRadius = S(6),
                FillColor = _accent,
                HoverColor = _accentHover,
                ForeColor = Color.White,
                BorderColor = Color.Transparent,
                Font = new Font("Microsoft YaHei UI", 9.5f, FontStyle.Bold, GraphicsUnit.Point)
            };
            _btnPrimary.Click += OnPrimaryClick;

            _footerPanel.Controls.Add(_btnCancel);
            _footerPanel.Controls.Add(_btnPrimary);
            Controls.Add(_footerPanel);

            // --- 页面 1: 准备安装 ---
            _readyPanel = new Panel
            {
                Bounds = new Rectangle(0, S(104), S(540), S(184)),
                BackColor = _bgColor
            };

            var lblDir = new Label
            {
                Text = "安装目录",
                Font = new Font("Microsoft YaHei UI", 9.5f, FontStyle.Bold, GraphicsUnit.Point),
                ForeColor = _textPrimary,
                Location = new Point(S(26), S(20)),
                Size = new Size(S(200), S(26))
            };

            var inputBoxPanel = new Panel
            {
                Bounds = new Rectangle(S(26), S(48), S(388), S(38)),
                BackColor = _inputBg
            };
            inputBoxPanel.Paint += delegate(object sender, PaintEventArgs e)
            {
                using (var pen = new Pen(_borderColor, 1))
                {
                    e.Graphics.DrawRectangle(pen, 0, 0, inputBoxPanel.Width - 1, inputBoxPanel.Height - 1);
                }
            };

            _txtPath = new TextBox
            {
                Text = GetDefaultInstallPath(),
                BorderStyle = BorderStyle.None,
                AutoSize = false,
                BackColor = _inputBg,
                ForeColor = _textPrimary,
                Font = new Font("Microsoft YaHei UI", 9.5f, FontStyle.Regular, GraphicsUnit.Point)
            };
            int txtH = Math.Max(_txtPath.PreferredHeight + S(6), S(26));
            if (txtH > inputBoxPanel.Height - 4) txtH = inputBoxPanel.Height - 4;
            int txtY = Math.Max(2, (inputBoxPanel.Height - txtH) / 2 + 1);
            _txtPath.Bounds = new Rectangle(S(10), txtY, S(368), txtH);
            _txtPath.TextChanged += delegate { UpdateDiskSpaceLabel(); };
            inputBoxPanel.Click += delegate { _txtPath.Focus(); };
            inputBoxPanel.Controls.Add(_txtPath);

            var btnBrowse = new ModernButton
            {
                Text = "浏览...",
                Bounds = new Rectangle(S(424), S(48), S(90), S(38)),
                CornerRadius = S(6),
                FillColor = _secondaryBg,
                HoverColor = _secondaryHover,
                ForeColor = _textPrimary,
                BorderColor = _borderColor
            };
            btnBrowse.Click += OnBrowseClick;

            _lblSpace = new Label
            {
                Text = "",
                Font = new Font("Microsoft YaHei UI", 8.5f, FontStyle.Regular, GraphicsUnit.Point),
                ForeColor = _textSecondary,
                Location = new Point(S(26), S(96)),
                Size = new Size(S(488), S(26))
            };

            _chkDesktopShortcut = new CheckBox
            {
                Text = "创建桌面快捷方式",
                Checked = true,
                Font = new Font("Microsoft YaHei UI", 9.5f, FontStyle.Regular, GraphicsUnit.Point),
                ForeColor = _textPrimary,
                BackColor = _bgColor,
                Location = new Point(S(26), S(130)),
                Size = new Size(S(260), S(30))
            };

            _readyPanel.Controls.Add(lblDir);
            _readyPanel.Controls.Add(inputBoxPanel);
            _readyPanel.Controls.Add(btnBrowse);
            _readyPanel.Controls.Add(_lblSpace);
            _readyPanel.Controls.Add(_chkDesktopShortcut);
            Controls.Add(_readyPanel);

            // --- 页面 2: 正在安装 ---
            _progressPanel = new Panel
            {
                Bounds = new Rectangle(0, S(104), S(540), S(184)),
                BackColor = _bgColor,
                Visible = false
            };

            _lblStatus = new Label
            {
                Text = "正在准备安装环境...",
                Font = new Font("Microsoft YaHei UI", 10f, FontStyle.Regular, GraphicsUnit.Point),
                ForeColor = _textPrimary,
                Location = new Point(S(26), S(42)),
                Size = new Size(S(410), S(28)),
                AutoEllipsis = true
            };

            _lblPercent = new Label
            {
                Text = "0%",
                Font = new Font("Microsoft YaHei UI", 10f, FontStyle.Bold, GraphicsUnit.Point),
                ForeColor = _accent,
                TextAlign = ContentAlignment.MiddleRight,
                Location = new Point(S(444), S(42)),
                Size = new Size(S(70), S(28))
            };

            _progressBar = new ModernProgressBar
            {
                Bounds = new Rectangle(S(26), S(80), S(488), S(14)),
                TrackColor = _borderColor,
                FillColor = _accent,
                Value = 0
            };

            var lblWait = new Label
            {
                Text = "正在部署程序文件，请稍候片刻...",
                Font = new Font("Microsoft YaHei UI", 8.5f, FontStyle.Regular, GraphicsUnit.Point),
                ForeColor = _textSecondary,
                Location = new Point(S(26), S(108)),
                Size = new Size(S(488), S(28))
            };

            _progressPanel.Controls.Add(_lblStatus);
            _progressPanel.Controls.Add(_lblPercent);
            _progressPanel.Controls.Add(_progressBar);
            _progressPanel.Controls.Add(lblWait);
            Controls.Add(_progressPanel);

            // --- 页面 3: 安装完成 ---
            _donePanel = new Panel
            {
                Bounds = new Rectangle(0, S(104), S(540), S(184)),
                BackColor = _bgColor,
                Visible = false
            };

            _lblDoneTitle = new Label
            {
                Text = "✓  安装已完成",
                Font = new Font("Microsoft YaHei UI", 13f, FontStyle.Bold, GraphicsUnit.Point),
                ForeColor = _isDark ? Color.FromArgb(74, 222, 128) : Color.FromArgb(22, 163, 74),
                Location = new Point(S(26), S(28)),
                Size = new Size(S(488), S(34))
            };

            _lblDoneDetail = new Label
            {
                Text = "",
                Font = new Font("Microsoft YaHei UI", 9f, FontStyle.Regular, GraphicsUnit.Point),
                ForeColor = _textSecondary,
                Location = new Point(S(26), S(68)),
                Size = new Size(S(488), S(36))
            };

            _chkLaunch = new CheckBox
            {
                Text = "立即启动 " + AppName,
                Checked = true,
                Font = new Font("Microsoft YaHei UI", 9.5f, FontStyle.Regular, GraphicsUnit.Point),
                ForeColor = _textPrimary,
                BackColor = _bgColor,
                Location = new Point(S(26), S(118)),
                Size = new Size(S(320), S(30))
            };

            _donePanel.Controls.Add(_lblDoneTitle);
            _donePanel.Controls.Add(_lblDoneDetail);
            _donePanel.Controls.Add(_chkLaunch);
            Controls.Add(_donePanel);

            UpdateDiskSpaceLabel();
        }

        private void UpdateDiskSpaceLabel()
        {
            try
            {
                string raw = (_txtPath.Text ?? "").Trim();
                if (raw.Length >= 2 && raw[1] == ':')
                {
                    string root = raw.Substring(0, 2) + "\\";
                    var di = new DriveInfo(root);
                    if (di.IsReady)
                    {
                        double gb = di.AvailableFreeSpace / (1024.0 * 1024.0 * 1024.0);
                        _lblSpace.ForeColor = _textSecondary;
                        _lblSpace.Text = string.Format("所需空间：约 50 MB    |    目标磁盘 ({0}) 可用空间：{1:F1} GB",
                            root.Substring(0, 2).ToUpperInvariant(), gb);
                        return;
                    }
                }
                _lblSpace.ForeColor = _dangerColor;
                _lblSpace.Text = "请输入有效的本地安装路径（例如 D:\\" + DefaultFolderName + "\\）";
            }
            catch
            {
                _lblSpace.ForeColor = _dangerColor;
                _lblSpace.Text = "无法识别所选磁盘，请重新选择有效的本地路径。";
            }
        }

        private void OnBrowseClick(object sender, EventArgs e)
        {
            string current = (_txtPath.Text ?? "").Trim();
            string initial = current;
            try
            {
                if (!Directory.Exists(initial))
                {
                    string parent = Path.GetDirectoryName(initial.TrimEnd('\\'));
                    if (!string.IsNullOrEmpty(parent) && Directory.Exists(parent))
                        initial = parent;
                    else
                        initial = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles);
                }
            }
            catch
            {
                initial = "";
            }

            string picked = ModernFolderPicker.PickFolder(Handle, "选择安装目录", initial);
            if (!string.IsNullOrEmpty(picked))
            {
                string trimmed = picked.TrimEnd('\\');
                string leaf = Path.GetFileName(trimmed);
                if (!string.Equals(leaf, DefaultFolderName, StringComparison.OrdinalIgnoreCase))
                {
                    trimmed = Path.Combine(trimmed.Length == 2 && trimmed[1] == ':' ? trimmed + "\\" : trimmed, DefaultFolderName);
                }
                _txtPath.Text = trimmed.TrimEnd('\\') + "\\";
            }
        }

        private void OnCancelClick(object sender, EventArgs e)
        {
            if (_isBusy)
            {
                RequestCancel();
            }
            else
            {
                ExitCode = 1602;
                Close();
            }
        }

        private void RequestCancel()
        {
            if (_cancelRequested) return;
            DialogResult dr = MessageBox.Show(
                this,
                "确定要取消当前操作吗？",
                AppName + " 安装程序",
                MessageBoxButtons.YesNo,
                MessageBoxIcon.Question
            );
            if (dr == DialogResult.Yes)
            {
                _cancelRequested = true;
                _lblStatus.Text = "正在取消并回滚更改...";
                _btnCancel.Enabled = false;
            }
        }

        private void OnPrimaryClick(object sender, EventArgs e)
        {
            if (_donePanel.Visible)
            {
                if (_chkLaunch.Visible && _chkLaunch.Checked)
                {
                    LaunchInstalledAppNonElevated();
                }
                ExitCode = 0;
                Close();
                return;
            }

            string targetDir = (_txtPath.Text ?? "").Trim();
            if (!ValidateTargetDirectory(ref targetDir))
            {
                return;
            }

            _installedDir = targetDir;
            _createDesktopShortcut = _chkDesktopShortcut.Checked;
            StartMsiOperation(false);
        }

        private void OnUninstallClick(object sender, EventArgs e)
        {
            DialogResult dr = MessageBox.Show(
                this,
                "确定要彻底卸载 " + AppName + " 吗？\n卸载将同时清理程序目录、快捷方式以及运行缓存。",
                AppName + " 卸载确认",
                MessageBoxButtons.YesNo,
                MessageBoxIcon.Warning
            );
            if (dr == DialogResult.Yes)
            {
                StartMsiOperation(true);
            }
        }

        private bool ValidateTargetDirectory(ref string dir)
        {
            if (string.IsNullOrWhiteSpace(dir) || dir.Length < 3 || dir[1] != ':' || dir[2] != '\\')
            {
                MessageBox.Show(this, "请输入完整的本地目录路径（例如 D:\\" + DefaultFolderName + "\\）。",
                    "路径无效", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                return false;
            }

            string root = dir.Substring(0, 3);
            try
            {
                var di = new DriveInfo(root);
                if (!di.IsReady)
                {
                    MessageBox.Show(this, "目标磁盘 " + root + " 不可用，请重新选择。",
                        "磁盘不可用", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                    return false;
                }
                if (di.AvailableFreeSpace < 80L * 1024 * 1024)
                {
                    MessageBox.Show(this, "目标磁盘 " + root + " 剩余空间不足（至少需要 80 MB）。",
                        "空间不足", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                    return false;
                }
            }
            catch
            {
                MessageBox.Show(this, "无法访问目标磁盘 " + root + "，请重新选择。",
                    "路径无效", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                return false;
            }

            dir = dir.TrimEnd('\\') + "\\";
            return true;
        }

        private void StartMsiOperation(bool isUninstall)
        {
            _isBusy = true;
            _cancelRequested = false;
            _lastMsiError = "";
            _finishingSuccess = false;
            _pendingIsUninstall = isUninstall;
            lock (_progressLock)
            {
                _progressTotal = 100;
                _progressCurrent = 0;
                _progressDirection = 0;
                _progressStep = 0;
                _enableActionData = false;
                _phaseStart = isUninstall ? 5.0 : 8.0;
                _phaseEnd = 18.0;
                _execPassCount = 0;
                _targetProgress = 0.0;
            }
            _displayProgress = 0.0;

            _readyPanel.Visible = false;
            _donePanel.Visible = false;
            _progressPanel.Visible = true;
            _btnPrimary.Visible = false;
            if (_btnUninstall != null) _btnUninstall.Visible = false;
            _btnCancel.Enabled = true;
            _btnCancel.Text = "取消";
            _btnCancel.Location = new Point(S(426), S(17));
            _progressBar.Value = 0.0;
            _lblPercent.Text = "0%";
            _lblStatus.Text = isUninstall ? "正在准备卸载程序..." : "正在释放安装包资源...";

            if (_animTimer == null)
            {
                _animTimer = new System.Windows.Forms.Timer();
                _animTimer.Interval = 30;
                _animTimer.Tick += OnProgressAnimTick;
            }
            _animTimer.Start();

            var thread = new Thread(delegate() { RunMsiWorker(isUninstall); });
            thread.IsBackground = true;
            thread.Start();
        }

        private void OnProgressAnimTick(object sender, EventArgs e)
        {
            if (IsDisposed) return;

            if (_finishingSuccess)
            {
                double rem = 100.0 - _displayProgress;
                double step = Math.Max(1.8, rem * 0.28);
                _displayProgress = Math.Min(100.0, _displayProgress + step);
                _progressBar.Value = _displayProgress;
                _lblPercent.Text = ((int)Math.Floor(_displayProgress + 0.001)) + "%";

                if (_displayProgress >= 99.9)
                {
                    _displayProgress = 100.0;
                    _progressBar.Value = 100.0;
                    _lblPercent.Text = "100%";
                    _animTimer.Stop();
                    _finishingSuccess = false;
                    ShowDonePanel(_pendingIsUninstall);
                }
                return;
            }

            double target;
            double phaseEnd;
            lock (_progressLock)
            {
                target = _targetProgress;
                phaseEnd = _phaseEnd;
            }

            if (_displayProgress < target)
            {
                double diff = target - _displayProgress;
                double step = Math.Max(0.25, Math.Min(2.2, diff * 0.16));
                _displayProgress = Math.Min(target, _displayProgress + step);
            }
            else if (_displayProgress < 96.0)
            {
                // 静默耗时阶段（如权限配置、产品注册）缓慢平滑推进，避免视觉卡死
                double ceiling = Math.Min(96.0, Math.Max(target + 6.0, phaseEnd));
                if (_displayProgress < ceiling)
                {
                    double slowStep = Math.Max(0.03, (ceiling - _displayProgress) * 0.008);
                    _displayProgress = Math.Min(ceiling, _displayProgress + slowStep);
                }
            }

            _progressBar.Value = _displayProgress;
            int shownPct = (int)Math.Floor(_displayProgress + 0.001);
            if (shownPct > 99) shownPct = 99;
            _lblPercent.Text = shownPct + "%";
        }

        private void SetTargetProgress(double pct)
        {
            if (pct < 0.0) pct = 0.0;
            if (pct > 97.0) pct = 97.0;
            lock (_progressLock)
            {
                if (pct > _targetProgress)
                {
                    _targetProgress = pct;
                }
            }
        }

        private void RunMsiWorker(bool isUninstall)
        {
            string tempDir = Path.Combine(Path.GetTempPath(), "xuexitong_setup_" + Guid.NewGuid().ToString("N"));
            string tempMsi = Path.Combine(tempDir, "payload.msi");
            string logFile = Path.Combine(Path.GetTempPath(), "xuexitong_install.log");
            uint msiResult = 1603;

            NativeMethods.InstallUIHandlerW handler = new NativeMethods.InstallUIHandlerW(OnMsiExternalUi);
            GCHandle handlerPin = GCHandle.Alloc(handler);

            try
            {
                if (!isUninstall)
                {
                    Directory.CreateDirectory(tempDir);
                    using (Stream res = Assembly.GetExecutingAssembly().GetManifestResourceStream("payload.msi"))
                    {
                        if (res == null)
                        {
                            throw new InvalidOperationException("安装包缺少内嵌 MSI 数据资源。");
                        }
                        long totalBytes = res.Length > 0 ? res.Length : 1;
                        long copied = 0;
                        byte[] buf = new byte[262144];
                        using (var fs = new FileStream(tempMsi, FileMode.Create, FileAccess.Write, FileShare.None))
                        {
                            int read;
                            while ((read = res.Read(buf, 0, buf.Length)) > 0)
                            {
                                if (_cancelRequested) break;
                                fs.Write(buf, 0, read);
                                copied += read;
                                SetTargetProgress(8.0 * copied / totalBytes);
                            }
                        }
                    }
                }

                SetTargetProgress(isUninstall ? 5.0 : 8.0);
                UpdateUiStatusOnly(isUninstall ? "正在执行系统卸载..." : "正在启动 Windows Installer...");

                IntPtr dummyWnd = IntPtr.Zero;
                NativeMethods.MsiSetInternalUI(NativeMethods.INSTALLUILEVEL_NONE, ref dummyWnd);
                NativeMethods.MsiEnableLogW(
                    NativeMethods.INSTALLLOGMODE_FATALEXIT |
                    NativeMethods.INSTALLLOGMODE_ERROR |
                    NativeMethods.INSTALLLOGMODE_WARNING |
                    NativeMethods.INSTALLLOGMODE_ACTIONSTART,
                    logFile,
                    0);

                uint filter =
                    NativeMethods.INSTALLLOGMODE_FATALEXIT |
                    NativeMethods.INSTALLLOGMODE_ERROR |
                    NativeMethods.INSTALLLOGMODE_ACTIONSTART |
                    NativeMethods.INSTALLLOGMODE_ACTIONDATA |
                    NativeMethods.INSTALLLOGMODE_PROGRESS |
                    NativeMethods.INSTALLLOGMODE_COMMONDATA;

                NativeMethods.InstallUIHandlerW prevHandler = NativeMethods.MsiSetExternalUIW(handler, filter, IntPtr.Zero);
                try
                {
                    if (isUninstall)
                    {
                        msiResult = NativeMethods.MsiConfigureProductExW(
                            _existingProductCode,
                            NativeMethods.INSTALLLEVEL_DEFAULT,
                            NativeMethods.INSTALLSTATE_ABSENT,
                            "REMOVE=ALL REBOOT=ReallySuppress");
                    }
                    else
                    {
                        string desktopFlag = _createDesktopShortcut ? "1" : "0";
                        string props;
                        if (_isSameVersionInstalled)
                        {
                            props = "INSTALLDIR_OVERRIDE=1 INSTALLFOLDER=\"" + _installedDir + "\" CREATE_DESKTOP_SHORTCUT=" + desktopFlag + " REINSTALL=ALL REINSTALLMODE=vomus REBOOT=ReallySuppress";
                        }
                        else
                        {
                            props = "INSTALLDIR_OVERRIDE=1 INSTALLFOLDER=\"" + _installedDir + "\" CREATE_DESKTOP_SHORTCUT=" + desktopFlag + " REBOOT=ReallySuppress";
                        }
                        msiResult = NativeMethods.MsiInstallProductW(tempMsi, props);
                    }
                }
                finally
                {
                    NativeMethods.MsiSetExternalUIW(prevHandler, 0, IntPtr.Zero);
                }
            }
            catch (Exception ex)
            {
                _lastMsiError = ex.Message;
                msiResult = 1603;
            }
            finally
            {
                if (handlerPin.IsAllocated) handlerPin.Free();
                try
                {
                    if (Directory.Exists(tempDir))
                        Directory.Delete(tempDir, true);
                }
                catch { }
            }

            BeginInvoke(new Action(delegate()
            {
                OnMsiOperationCompleted(isUninstall, msiResult, logFile);
            }));
        }

        private int OnMsiExternalUi(IntPtr context, uint messageType, string message)
        {
            if (_cancelRequested)
            {
                return NativeMethods.IDCANCEL;
            }

            uint mt = messageType & 0xFF000000u;
            if (mt == NativeMethods.INSTALLMESSAGE_PROGRESS)
            {
                HandleProgressMessage(message);
                return NativeMethods.IDOK;
            }
            if (mt == NativeMethods.INSTALLMESSAGE_ACTIONDATA)
            {
                lock (_progressLock)
                {
                    if (_enableActionData && _progressStep > 0)
                    {
                        _progressCurrent += (_progressDirection == 0 ? _progressStep : -_progressStep);
                        PushProgressPctLocked();
                    }
                }
                return NativeMethods.IDOK;
            }
            if (mt == NativeMethods.INSTALLMESSAGE_ACTIONSTART)
            {
                string friendly = MapActionMessage(message);
                if (!string.IsNullOrEmpty(friendly))
                {
                    UpdateUiStatusOnly(friendly);
                }
                NudgeProgressByAction(message);
                return NativeMethods.IDOK;
            }
            if (mt == NativeMethods.INSTALLMESSAGE_ERROR || mt == NativeMethods.INSTALLMESSAGE_FATALEXIT)
            {
                if (!string.IsNullOrWhiteSpace(message))
                {
                    _lastMsiError = message;
                }
                return NativeMethods.IDOK;
            }
            return 0;
        }

        private void HandleProgressMessage(string msg)
        {
            if (string.IsNullOrEmpty(msg)) return;
            int f1, f2, f3, f4;
            if (!TryParseProgressFields(msg, out f1, out f2, out f3, out f4)) return;

            lock (_progressLock)
            {
                if (f1 == 0)
                {
                    _progressTotal = f2 > 0 ? f2 : 100;
                    _progressDirection = f3;
                    _progressCurrent = (f3 == 0) ? 0 : _progressTotal;
                    _enableActionData = false;

                    // f4 == 1 为脚本生成阶段（耗时极短），仅占 8%~18%；
                    // f4 == 0 为真正执行阶段（复制文件/权限/注册），占主要进度区间
                    if (f4 == 1)
                    {
                        _phaseStart = Math.Max(_targetProgress, 8.0);
                        _phaseEnd = Math.Max(_phaseStart + 2.0, 18.0);
                        if (_phaseEnd > 22.0) _phaseEnd = 22.0;
                    }
                    else
                    {
                        _execPassCount++;
                        _phaseStart = Math.Max(_targetProgress, 18.0);
                        if (_isUpgrade && _execPassCount == 1)
                        {
                            _phaseEnd = 45.0;
                        }
                        else
                        {
                            _phaseEnd = 95.0;
                        }
                        if (_phaseEnd < _phaseStart + 2.0) _phaseEnd = Math.Min(96.0, _phaseStart + 2.0);
                    }
                }
                else if (f1 == 1)
                {
                    _progressStep = f2;
                    _enableActionData = (f3 == 1);
                }
                else if (f1 == 2)
                {
                    if (_progressTotal > 0)
                    {
                        _progressCurrent += (_progressDirection == 0 ? f2 : -f2);
                        PushProgressPctLocked();
                    }
                }
                else if (f1 == 3)
                {
                    _progressTotal += f2;
                }
            }
        }

        private static bool TryParseProgressFields(string msg, out int f1, out int f2, out int f3, out int f4)
        {
            f1 = f2 = f3 = f4 = 0;
            string[] parts = msg.Split(new[] { ' ' }, StringSplitOptions.RemoveEmptyEntries);
            bool found1 = false;
            for (int i = 0; i < parts.Length - 1; i++)
            {
                if (parts[i] == "1:") { int.TryParse(parts[i + 1], out f1); found1 = true; }
                else if (parts[i] == "2:") { int.TryParse(parts[i + 1], out f2); }
                else if (parts[i] == "3:") { int.TryParse(parts[i + 1], out f3); }
                else if (parts[i] == "4:") { int.TryParse(parts[i + 1], out f4); }
            }
            return found1;
        }

        private void PushProgressPct()
        {
            lock (_progressLock)
            {
                PushProgressPctLocked();
            }
        }

        private void PushProgressPctLocked()
        {
            if (_progressTotal <= 0) return;
            double ratio = (double)_progressCurrent / (double)_progressTotal;
            if (ratio < 0.0) ratio = 0.0;
            if (ratio > 1.0) ratio = 1.0;
            double mapped = _phaseStart + ratio * (_phaseEnd - _phaseStart);
            if (mapped > 96.0) mapped = 96.0;
            if (mapped > _targetProgress)
            {
                _targetProgress = mapped;
            }
        }

        private void NudgeProgressByAction(string msg)
        {
            if (string.IsNullOrEmpty(msg)) return;
            if (msg.IndexOf("InstallValidate", StringComparison.OrdinalIgnoreCase) >= 0)
                SetTargetProgress(14.0);
            else if (msg.IndexOf("CreateShortcuts", StringComparison.OrdinalIgnoreCase) >= 0)
                SetTargetProgress(86.0);
            else if (msg.IndexOf("SecureObjects", StringComparison.OrdinalIgnoreCase) >= 0)
                SetTargetProgress(91.0);
            else if (msg.IndexOf("RegisterProduct", StringComparison.OrdinalIgnoreCase) >= 0 ||
                     msg.IndexOf("PublishProduct", StringComparison.OrdinalIgnoreCase) >= 0)
                SetTargetProgress(95.0);
        }

        private static string MapActionMessage(string msg)
        {
            if (string.IsNullOrEmpty(msg)) return null;
            if (msg.IndexOf("InstallFiles", StringComparison.OrdinalIgnoreCase) >= 0)
                return "正在部署程序文件与独立 Python 运行环境...";
            if (msg.IndexOf("RemoveFiles", StringComparison.OrdinalIgnoreCase) >= 0)
                return "正在清理旧版文件与缓存...";
            if (msg.IndexOf("CreateShortcuts", StringComparison.OrdinalIgnoreCase) >= 0)
                return "正在创建桌面与开始菜单快捷方式...";
            if (msg.IndexOf("SecureObjects", StringComparison.OrdinalIgnoreCase) >= 0)
                return "正在配置安装目录读写权限...";
            if (msg.IndexOf("RegisterProduct", StringComparison.OrdinalIgnoreCase) >= 0 ||
                msg.IndexOf("PublishProduct", StringComparison.OrdinalIgnoreCase) >= 0)
                return "正在向系统注册应用与卸载信息...";
            if (msg.IndexOf("RemoveExistingProducts", StringComparison.OrdinalIgnoreCase) >= 0)
                return "正在平滑升级旧版本（保留用户配置）...";
            if (msg.IndexOf("InstallValidate", StringComparison.OrdinalIgnoreCase) >= 0)
                return "正在检查磁盘空间与安装环境...";
            return null;
        }

        private void UpdateUiStatusOnly(string status)
        {
            if (IsDisposed || !IsHandleCreated) return;
            try
            {
                BeginInvoke(new Action(delegate()
                {
                    if (!IsDisposed && !string.IsNullOrEmpty(status))
                        _lblStatus.Text = status;
                }));
            }
            catch { }
        }

        private void UpdateUiProgress(string status, int pct)
        {
            if (IsDisposed || !IsHandleCreated) return;
            try
            {
                BeginInvoke(new Action(delegate()
                {
                    if (IsDisposed) return;
                    if (!string.IsNullOrEmpty(status)) _lblStatus.Text = status;
                    if (pct > _progressBar.Value || pct == 0 || pct == 100)
                    {
                        _progressBar.Value = pct;
                        _lblPercent.Text = pct + "%";
                    }
                }));
            }
            catch { }
        }

        private void OnMsiOperationCompleted(bool isUninstall, uint msiResult, string logFile)
        {
            _isBusy = false;

            if (msiResult == 0 || msiResult == 3010)
            {
                _pendingIsUninstall = isUninstall;
                _finishingSuccess = true;
                _btnCancel.Enabled = false;
                _lblStatus.Text = isUninstall ? "正在完成卸载..." : "正在完成安装...";
                if (_animTimer != null && !_animTimer.Enabled)
                {
                    _animTimer.Start();
                }
                return;
            }

            if (_animTimer != null) _animTimer.Stop();

            if (msiResult == 1602 || _cancelRequested)
            {
                _progressPanel.Visible = false;
                _readyPanel.Visible = true;
                _btnPrimary.Visible = true;
                if (_btnUninstall != null) _btnUninstall.Visible = true;
                _btnCancel.Visible = true;
                _btnCancel.Enabled = true;
                _btnCancel.Location = new Point(S(316), S(17));
                return;
            }

            string errDetail = string.IsNullOrEmpty(_lastMsiError)
                ? ("Windows Installer 返回错误码：" + msiResult)
                : (_lastMsiError + "\n（错误码：" + msiResult + "）");
            MessageBox.Show(
                this,
                (isUninstall ? "卸载失败：\n\n" : "安装失败：\n\n") + errDetail + "\n\n详细日志已保存至：\n" + logFile,
                AppName + " 安装程序",
                MessageBoxButtons.OK,
                MessageBoxIcon.Error
            );

            _progressPanel.Visible = false;
            _readyPanel.Visible = true;
            _btnPrimary.Visible = true;
            if (_btnUninstall != null) _btnUninstall.Visible = true;
            _btnCancel.Visible = true;
            _btnCancel.Enabled = true;
            _btnCancel.Location = new Point(S(316), S(17));
        }

        private void ShowDonePanel(bool isUninstall)
        {
            _progressPanel.Visible = false;
            _donePanel.Visible = true;
            _btnCancel.Visible = false;
            _btnPrimary.Visible = true;
            _btnPrimary.Text = "完成";
            _btnPrimary.Location = new Point(S(414), S(17));

            if (isUninstall)
            {
                _lblDoneTitle.Text = "✓  卸载已完成";
                _lblDoneDetail.Text = AppName + " 已从本机完全移除，相关快捷方式与运行缓存已清理干净。";
                _chkLaunch.Visible = false;
            }
            else
            {
                _lblDoneTitle.Text = _isUpgrade ? "✓  升级安装已完成" : "✓  安装已完成";
                _lblDoneDetail.Text = "安装位置：" + _installedDir;
                _chkLaunch.Visible = true;
                _chkLaunch.Checked = true;
            }
        }

        private void LaunchInstalledAppNonElevated()
        {
            try
            {
                string exePath = Path.Combine(_installedDir, MainExeName);
                if (!File.Exists(exePath)) return;

                // 通过 explorer.exe 以当前普通用户（非管理员）身份启动主程序
                var psi = new ProcessStartInfo
                {
                    FileName = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Windows), "explorer.exe"),
                    Arguments = "\"" + exePath + "\"",
                    UseShellExecute = false
                };
                Process.Start(psi);
            }
            catch { }
        }

        private static string GetEmbeddedText(string resourceName, string fallback)
        {
            try
            {
                using (Stream s = Assembly.GetExecutingAssembly().GetManifestResourceStream(resourceName))
                {
                    if (s != null)
                    {
                        using (var sr = new StreamReader(s, Encoding.UTF8))
                        {
                            string t = sr.ReadToEnd().Trim();
                            if (!string.IsNullOrEmpty(t)) return t;
                        }
                    }
                }
            }
            catch { }
            return fallback;
        }

        private static bool IsSystemDarkMode()
        {
            try
            {
                using (var key = Registry.CurrentUser.OpenSubKey(@"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize", false))
                {
                    if (key != null)
                    {
                        object val = key.GetValue("AppsUseLightTheme");
                        if (val is int) return ((int)val) == 0;
                    }
                }
            }
            catch { }
            return false;
        }

        private static void ApplyDarkTitleBar(IntPtr hwnd, bool dark)
        {
            int useDark = dark ? 1 : 0;
            try
            {
                if (NativeMethods.DwmSetWindowAttribute(hwnd, 20, ref useDark, sizeof(int)) != 0)
                {
                    NativeMethods.DwmSetWindowAttribute(hwnd, 19, ref useDark, sizeof(int));
                }
            }
            catch { }
        }
    }

    internal sealed class ModernButton : Control
    {
        public Color FillColor { get; set; }
        public Color HoverColor { get; set; }
        public Color BorderColor { get; set; }
        public int CornerRadius { get; set; }

        private bool _hovered;
        private bool _pressed;

        public ModernButton()
        {
            SetStyle(ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer |
                     ControlStyles.UserPaint | ControlStyles.ResizeRedraw | ControlStyles.SupportsTransparentBackColor, true);
            Cursor = Cursors.Hand;
            CornerRadius = 6;
            BorderColor = Color.Transparent;
        }

        protected override void OnMouseEnter(EventArgs e) { _hovered = true; Invalidate(); base.OnMouseEnter(e); }
        protected override void OnMouseLeave(EventArgs e) { _hovered = false; _pressed = false; Invalidate(); base.OnMouseLeave(e); }
        protected override void OnMouseDown(MouseEventArgs e) { if (e.Button == MouseButtons.Left) { _pressed = true; Invalidate(); } base.OnMouseDown(e); }
        protected override void OnMouseUp(MouseEventArgs e) { _pressed = false; Invalidate(); base.OnMouseUp(e); }

        protected override void OnPaint(PaintEventArgs e)
        {
            e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
            var rect = new Rectangle(0, 0, Width - 1, Height - 1);
            Color bg = !Enabled ? Color.Gray : (_pressed || _hovered ? HoverColor : FillColor);

            using (var path = CreateRoundedRect(rect, CornerRadius))
            using (var brush = new SolidBrush(bg))
            {
                e.Graphics.FillPath(brush, path);
                if (BorderColor != Color.Transparent)
                {
                    using (var pen = new Pen(BorderColor, 1))
                    {
                        e.Graphics.DrawPath(pen, path);
                    }
                }
            }

            TextRenderer.DrawText(
                e.Graphics,
                Text,
                Font,
                ClientRectangle,
                Enabled ? ForeColor : Color.LightGray,
                TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter | TextFormatFlags.SingleLine
            );
        }

        private static GraphicsPath CreateRoundedRect(Rectangle bounds, int radius)
        {
            int d = radius * 2;
            var path = new GraphicsPath();
            if (d <= 0) { path.AddRectangle(bounds); return path; }
            path.AddArc(bounds.X, bounds.Y, d, d, 180, 90);
            path.AddArc(bounds.Right - d, bounds.Y, d, d, 270, 90);
            path.AddArc(bounds.Right - d, bounds.Bottom - d, d, d, 0, 90);
            path.AddArc(bounds.X, bounds.Bottom - d, d, d, 90, 90);
            path.CloseFigure();
            return path;
        }
    }

    internal sealed class ModernProgressBar : Control
    {
        private double _value;
        private int _lastFillW = -1;
        public Color TrackColor { get; set; }
        public Color FillColor { get; set; }

        public double Value
        {
            get { return _value; }
            set
            {
                double v = value < 0.0 ? 0.0 : (value > 100.0 ? 100.0 : value);
                if (Math.Abs(_value - v) > 0.001)
                {
                    _value = v;
                    int fillW = _value <= 0.0 ? 0 : (int)Math.Round((Width - 1) * (_value / 100.0));
                    if (fillW != _lastFillW)
                    {
                        _lastFillW = fillW;
                        Invalidate();
                    }
                }
            }
        }

        public ModernProgressBar()
        {
            SetStyle(ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer |
                     ControlStyles.UserPaint | ControlStyles.ResizeRedraw, true);
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
            int r = Height / 2;
            using (var trackPath = CreatePill(new Rectangle(0, 0, Width - 1, Height - 1), r))
            using (var trackBrush = new SolidBrush(TrackColor))
            {
                e.Graphics.FillPath(trackBrush, trackPath);
            }

            if (_value > 0)
            {
                int fillW = (int)Math.Round((Width - 1) * (_value / 100.0));
                if (fillW < Height) fillW = Math.Min(Width - 1, Height);
                using (var fillPath = CreatePill(new Rectangle(0, 0, fillW, Height - 1), r))
                using (var fillBrush = new SolidBrush(FillColor))
                {
                    e.Graphics.FillPath(fillBrush, fillPath);
                }
            }
        }

        private static GraphicsPath CreatePill(Rectangle rect, int r)
        {
            int d = Math.Min(r * 2, Math.Min(rect.Width, rect.Height));
            var path = new GraphicsPath();
            if (d <= 0) { path.AddRectangle(rect); return path; }
            path.AddArc(rect.X, rect.Y, d, d, 180, 90);
            path.AddArc(rect.Right - d, rect.Y, d, d, 270, 90);
            path.AddArc(rect.Right - d, rect.Bottom - d, d, d, 0, 90);
            path.AddArc(rect.X, rect.Bottom - d, d, d, 90, 90);
            path.CloseFigure();
            return path;
        }
    }

    // Windows 10/11 原生现代文件夹选择器 (COM IFileOpenDialog + FOS_PICKFOLDERS)
    internal static class ModernFolderPicker
    {
        private const uint FOS_PICKFOLDERS = 0x00000020;
        private const uint FOS_FORCEFILESYSTEM = 0x00000040;
        private const uint FOS_PATHMUSTEXIST = 0x00000800;
        private const uint SIGDN_FILESYSPATH = 0x80058000;

        public static string PickFolder(IntPtr ownerHwnd, string title, string initialDir)
        {
            IFileOpenDialog dialog = null;
            try
            {
                dialog = (IFileOpenDialog)new FileOpenDialogRCW();
                uint options;
                dialog.GetOptions(out options);
                dialog.SetOptions(options | FOS_PICKFOLDERS | FOS_FORCEFILESYSTEM | FOS_PATHMUSTEXIST);
                if (!string.IsNullOrEmpty(title))
                {
                    dialog.SetTitle(title);
                }
                if (!string.IsNullOrEmpty(initialDir) && Directory.Exists(initialDir))
                {
                    IShellItem folderItem;
                    Guid iid = typeof(IShellItem).GUID;
                    if (SHCreateItemFromParsingName(initialDir, IntPtr.Zero, ref iid, out folderItem) == 0 && folderItem != null)
                    {
                        dialog.SetFolder(folderItem);
                        Marshal.ReleaseComObject(folderItem);
                    }
                }

                int hr = dialog.Show(ownerHwnd);
                if (hr == 0)
                {
                    IShellItem resultItem;
                    dialog.GetResult(out resultItem);
                    if (resultItem != null)
                    {
                        try
                        {
                            string path;
                            resultItem.GetDisplayName(SIGDN_FILESYSPATH, out path);
                            return path;
                        }
                        finally
                        {
                            Marshal.ReleaseComObject(resultItem);
                        }
                    }
                }
            }
            catch
            {
                using (var fbd = new FolderBrowserDialog())
                {
                    fbd.Description = title;
                    if (!string.IsNullOrEmpty(initialDir) && Directory.Exists(initialDir))
                        fbd.SelectedPath = initialDir;
                    if (fbd.ShowDialog() == DialogResult.OK)
                        return fbd.SelectedPath;
                }
            }
            finally
            {
                if (dialog != null) Marshal.ReleaseComObject(dialog);
            }
            return null;
        }

        [DllImport("shell32.dll", CharSet = CharSet.Unicode)]
        private static extern int SHCreateItemFromParsingName(
            [MarshalAs(UnmanagedType.LPWStr)] string pszPath,
            IntPtr pbc,
            ref Guid riid,
            [MarshalAs(UnmanagedType.Interface)] out IShellItem ppv);

        [ComImport, Guid("DC1C5A9C-E88A-4dde-A5A1-60F82A20AEF7")]
        private class FileOpenDialogRCW { }

        [ComImport, Guid("42f85136-db7e-439c-85f1-e4075d135fc8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        private interface IFileOpenDialog
        {
            [PreserveSig] int Show(IntPtr hwndOwner);
            void SetFileTypes(uint cFileTypes, IntPtr rgFilterSpec);
            void SetFileTypeIndex(uint iFileType);
            void GetFileTypeIndex(out uint piFileType);
            void Advise(IntPtr pfde, out uint pdwCookie);
            void Unadvise(uint dwCookie);
            void SetOptions(uint fos);
            void GetOptions(out uint pfos);
            void SetDefaultFolder(IShellItem psi);
            void SetFolder(IShellItem psi);
            void GetFolder(out IShellItem ppsi);
            void GetCurrentSelection(out IShellItem ppsi);
            void SetFileName([MarshalAs(UnmanagedType.LPWStr)] string pszName);
            void GetFileName([MarshalAs(UnmanagedType.LPWStr)] out string pszName);
            void SetTitle([MarshalAs(UnmanagedType.LPWStr)] string pszTitle);
            void SetOkButtonLabel([MarshalAs(UnmanagedType.LPWStr)] string pszText);
            void SetFileNameLabel([MarshalAs(UnmanagedType.LPWStr)] string pszLabel);
            void GetResult(out IShellItem ppsi);
            void AddPlace(IShellItem psi, int fdap);
            void SetDefaultExtension([MarshalAs(UnmanagedType.LPWStr)] string pszDefaultExtension);
            void Close(int hr);
            void SetClientGuid(ref Guid guid);
            void ClearClientData();
            void SetFilter(IntPtr pFilter);
        }

        [ComImport, Guid("43826D1E-E718-42EE-BC55-A1E261C37BFE"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        private interface IShellItem
        {
            void BindToHandler(IntPtr pbc, ref Guid bhid, ref Guid riid, out IntPtr ppv);
            void GetParent(out IShellItem ppsi);
            void GetDisplayName(uint sigdnName, [MarshalAs(UnmanagedType.LPWStr)] out string ppszName);
            void GetAttributes(uint sfgaoMask, out uint psfgaoAttribs);
            void Compare(IShellItem psi, uint hint, out int piOrder);
        }
    }

    internal static class NativeMethods
    {
        public const int INSTALLUILEVEL_NONE = 2;
        public const int INSTALLLEVEL_DEFAULT = 0;
        public const int INSTALLSTATE_ABSENT = 2;

        public const int IDOK = 1;
        public const int IDCANCEL = 2;

        public const uint INSTALLLOGMODE_FATALEXIT = 0x00000001;
        public const uint INSTALLLOGMODE_ERROR = 0x00000002;
        public const uint INSTALLLOGMODE_WARNING = 0x00000004;
        public const uint INSTALLLOGMODE_ACTIONSTART = 0x00000100;
        public const uint INSTALLLOGMODE_ACTIONDATA = 0x00000200;
        public const uint INSTALLLOGMODE_COMMONDATA = 0x00000400;
        public const uint INSTALLLOGMODE_PROGRESS = 0x00000800;

        public const uint INSTALLMESSAGE_FATALEXIT = 0x00000000;
        public const uint INSTALLMESSAGE_ERROR = 0x01000000;
        public const uint INSTALLMESSAGE_ACTIONSTART = 0x08000000;
        public const uint INSTALLMESSAGE_ACTIONDATA = 0x09000000;
        public const uint INSTALLMESSAGE_PROGRESS = 0x0A000000;

        [UnmanagedFunctionPointer(CallingConvention.Winapi, CharSet = CharSet.Unicode)]
        public delegate int InstallUIHandlerW(IntPtr pvContext, uint iMessageType, [MarshalAs(UnmanagedType.LPWStr)] string szMessage);

        [DllImport("msi.dll", CharSet = CharSet.Unicode)]
        public static extern int MsiSetInternalUI(int dwUILevel, ref IntPtr phWnd);

        [DllImport("msi.dll", CharSet = CharSet.Unicode)]
        public static extern InstallUIHandlerW MsiSetExternalUIW(InstallUIHandlerW puiHandler, uint dwMessageFilter, IntPtr pvContext);

        [DllImport("msi.dll", CharSet = CharSet.Unicode)]
        public static extern uint MsiEnableLogW(uint dwLogMode, string szLogFile, uint dwLogAttributes);

        [DllImport("msi.dll", CharSet = CharSet.Unicode)]
        public static extern uint MsiInstallProductW(string szPackagePath, string szCommandLine);

        [DllImport("msi.dll", CharSet = CharSet.Unicode)]
        public static extern uint MsiConfigureProductExW(string szProduct, int iInstallLevel, int eInstallState, string szCommandLine);

        [DllImport("msi.dll", CharSet = CharSet.Unicode)]
        public static extern uint MsiEnumRelatedProductsW(string lpUpgradeCode, uint dwReserved, uint iProductIndex, StringBuilder lpProductBuf);

        [DllImport("dwmapi.dll")]
        public static extern int DwmSetWindowAttribute(IntPtr hwnd, int attr, ref int attrValue, int attrSize);
    }
}
