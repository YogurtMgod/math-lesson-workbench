"""Template matches the supplied source examples; diagrams are always TikZ."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import threading
from .config import DATA, XELATEX
from .choices import format_choices
from .blanks import format_blanks
from .choice_figures import connect_choice_figures
from .runtime_control import run_process, cancellable_lock

PREAMBLE = r'''% !TEX program = xelatex
\documentclass[letterpaper]{ctexart}
\usepackage{geometry,fancyhdr,amsmath,amsfonts,amsthm,amssymb,bm,mathrsfs,lastpage}
\usepackage{caption,float,enumitem,array,longtable,multirow,makecell,tikz,pgfplots}
\xeCJKDeclareCharClass{CJK}{"2460 -> "2473}
\usetikzlibrary{calc,angles,quotes,arrows.meta,intersections,patterns,positioning,3d,decorations.pathreplacing,shapes.geometric}
\pgfplotsset{compat=1.18}
\geometry{left=2.5cm,right=2.5cm,top=2cm,bottom=1.8cm}
\pagestyle{fancy}\fancyhf{}
\lhead{作者：数学备课工作台}\rhead{学无定法，贵在坚持}
\cfoot{第 $\thepage$ 页（共 $\pageref{LastPage}$ 页）}
\setlength{\headheight}{13pt}
\renewcommand{\arraystretch}{1.5}\setlength{\tabcolsep}{2mm}
\linespread{1.65}\selectfont
\setlist[enumerate]{leftmargin=*,itemsep=0.35em,topsep=0.25em}
\newcommand{\blank}{\underline{\hspace{3cm}}}
\newcommand{\choiceblank}{\((\qquad)\)}
\newcommand{\qitem}[1]{\par\medskip\noindent\textbf{$#1$.}\ }
% Scanned geometry questions sometimes use this arc notation command.
\providecommand{\wideparen}[1]{\overset{\frown}{#1}}
% Options use the example's paragraph columns, with a shared column start.
% Measure actual typeset widths too: a crowded row falls back to fewer columns.
\newsavebox{\beikechoicebox}
\newcommand{\beikecheckwidth}[2]{\sbox{\beikechoicebox}{#2}\ifdim\wd\beikechoicebox>#1\relax\def\beikefits{0}\fi}
\newcommand{\beikecheckfour}[5]{\def\beikefits{1}\beikecheckwidth{#1}{$\mathrm{A}.$~#2}\beikecheckwidth{#1}{$\mathrm{B}.$~#3}\beikecheckwidth{#1}{$\mathrm{C}.$~#4}\beikecheckwidth{#1}{$\mathrm{D}.$~#5}}
\newcommand{\beikeoptionline}[2]{\par\noindent\hangindent=2em\hangafter=1 $\mathrm{#1}.$~#2\par}
\newcommand{\beikechoices}[5]{\par\begingroup\def\beikecols{#1}%
  \ifnum\beikecols=4\relax
    \beikecheckfour{0.22\linewidth}{#2}{#3}{#4}{#5}%
    \ifnum\beikefits=0\relax\def\beikecols{2}\fi
  \fi
  \ifnum\beikecols=2\relax
    \beikecheckfour{0.45\linewidth}{#2}{#3}{#4}{#5}%
    \ifnum\beikefits=0\relax\def\beikecols{1}\fi
  \fi
  \ifnum\beikecols=4\relax
    \noindent\begin{tabular}{@{}*{3}{>{\raggedright\arraybackslash}p{0.22\linewidth}@{\hspace{0.04\linewidth}}}>{\raggedright\arraybackslash}p{0.22\linewidth}@{}}
    $\mathrm{A}.$~#2 & $\mathrm{B}.$~#3 & $\mathrm{C}.$~#4 & $\mathrm{D}.$~#5
    \end{tabular}\par
  \else\ifnum\beikecols=2\relax
    \noindent\begin{tabular}{@{}>{\raggedright\arraybackslash}p{0.45\linewidth}@{\hspace{0.10\linewidth}}>{\raggedright\arraybackslash}p{0.45\linewidth}@{}}
    $\mathrm{A}.$~#2 & $\mathrm{B}.$~#3 \\
    $\mathrm{C}.$~#4 & $\mathrm{D}.$~#5
    \end{tabular}\par
  \else
    \beikeoptionline{A}{#2}\beikeoptionline{B}{#3}\beikeoptionline{C}{#4}\beikeoptionline{D}{#5}%
  \fi\fi\endgroup}
\newcommand{\choiceoptions}[4]{\beikechoices{2}{#1}{#2}{#3}{#4}}
\newcommand{\twoc}[4]{\beikechoices{2}{$#1$}{$#2$}{$#3$}{$#4$}}
\newcommand{\fourc}[4]{\beikechoices{4}{$#1$}{$#2$}{$#3$}{$#4$}}
% Figure choices carry their own A/B/C/D caption directly below each drawing.
\newsavebox{\beikefigurebox}
\newcommand{\beikefigurecell}[2]{\begin{minipage}[t]{\linewidth}\centering\linespread{1}\selectfont
  \sbox{\beikefigurebox}{#2}%
  \ifdim\wd\beikefigurebox>\linewidth\resizebox{\linewidth}{!}{\usebox{\beikefigurebox}}\else\usebox{\beikefigurebox}\fi
  \par\smallskip $\mathrm{#1}.$\par\end{minipage}}
\newcommand{\beikefigurechoices}[5]{\par\smallskip\begingroup\def\beikecols{#1}%
  \ifnum\beikecols=4\relax
    \beikecheckfour{0.22\linewidth}{#2}{#3}{#4}{#5}%
    \ifnum\beikefits=0\relax\def\beikecols{2}\fi
  \fi
  \ifnum\beikecols=2\relax
    \beikecheckfour{0.45\linewidth}{#2}{#3}{#4}{#5}%
    \ifnum\beikefits=0\relax\def\beikecols{1}\fi
  \fi
  \ifnum\beikecols=4\relax
    \noindent\begin{tabular}{@{}*{3}{p{0.22\linewidth}@{\hspace{0.04\linewidth}}}p{0.22\linewidth}@{}}
    \beikefigurecell{A}{#2}&\beikefigurecell{B}{#3}&\beikefigurecell{C}{#4}&\beikefigurecell{D}{#5}\end{tabular}
  \else\ifnum\beikecols=2\relax
    \noindent\begin{tabular}{@{}p{0.45\linewidth}@{\hspace{0.10\linewidth}}p{0.45\linewidth}@{}}
    \beikefigurecell{A}{#2}&\beikefigurecell{B}{#3}\\[1em]
    \beikefigurecell{C}{#4}&\beikefigurecell{D}{#5}\end{tabular}
  \else
    \beikefigurecell{A}{#2}\par\medskip\beikefigurecell{B}{#3}\par\medskip
    \beikefigurecell{C}{#4}\par\medskip\beikefigurecell{D}{#5}
  \fi\fi\par\endgroup}
\begin{document}
'''

# A fragment is content, never a new TeX program. Also isolate the TeX process
# with no-shell-escape and restrictive kpathsea file access below.
DENIED = re.compile(r'\\(?:input|include(?:graphics|only)?|openin|openout|read|write|immediate|special|directlua|lua\w*|csname|endcsname|catcode|mathcode|lccode|uccode|scantokens|def|gdef|edef|xdef|let|futurelet|newcommand|renewcommand|providecommand|newenvironment|renewenvironment|usepackage|RequirePackage|documentclass|makeatletter|ExplSyntaxOn|loop|repeat|every\w*|shipout|afterassignment|aftergroup|global|pdf\w*|XeTeX\w*|endinput|endlinechar|escapechar|jobname)(?![A-Za-z])', re.I)


class FragmentValidationError(ValueError):
    """Rejected generated/user content, distinct from provider or filesystem failure."""


def validate_fragment(text):
    if not isinstance(text, str):
        raise FragmentValidationError('正文与插图代码必须是文本')
    if len(text) > 100000:
        raise FragmentValidationError('单条内容过长，请拆分后保存')
    denied = DENIED.search(text)
    if denied or '^^' in text:
        # Report the command only, never its arguments or the supplied source.
        command = denied.group() if denied else '^^'
        raise FragmentValidationError('内容含不允许的文件访问、命令定义或执行指令：' + command)
    if re.search(r'\\(?:begin|end)\s*\{document\}', text):
        raise FragmentValidationError('请只填写正文片段，不要包含 document 环境')
    if re.search(r'(?:external/|externalize|shell escape|write18)', text, re.I):
        raise FragmentValidationError('不支持外部文件或外部绘图执行')
    return text


def escape(text):
    replacements = {'\\': r'\textbackslash{}', '&': r'\&', '%': r'\%', '$': r'\$', '#': r'\#', '_': r'\_', '{': r'\{', '}': r'\}', '~': r'\textasciitilde{}', '^': r'\textasciicircum{}'}
    return ''.join(replacements.get(c, c) for c in str(text))


def heading(text):
    # Titles entered in the UI are plain text, with Latin/digits in math mode.
    parts = re.split(r'([A-Za-z0-9]+)', str(text))
    return ''.join('$\\mathrm{' + p + '}$' if re.fullmatch(r'[A-Za-z0-9]+', p or ' ') else escape(p) for p in parts)


def make_document(items, title='', spacing=True, final=False):
    out = [PREAMBLE]
    if title:
        out.append(r'\begin{center}{\Large\bfseries ' + heading(title) + r'}\end{center}')
    for kind, section in [('knowledge', '知识总结'), ('exercise', '练习')]:
        group = [i for i in items if i['kind'] == kind]
        if not group:
            continue
        out.append(r'\section*{' + section + '}')
        for index, item in enumerate(group, 1):
            latex = format_blanks(validate_fragment(item['latex']))
            tikz = validate_fragment(item.get('tikz', ''))
            figure_choices = False
            if kind == 'exercise':
                latex, tikz, figure_choices = connect_choice_figures(latex, tikz, final)
                latex = format_choices(latex)
            missing = item.get('figure_required') and not tikz and r'\begin{tikzpicture}' not in latex
            if final and missing:
                raise ValueError('“' + item['title'] + '”的插图尚未重绘为 TikZ，请先补全或取消选择')
            out.append('% source-id: ' + item['id'] + '; review: ' + item['review'])
            if kind == 'knowledge':
                out.append(r'\subsection*{$\mathbf{' + str(index) + '}$ ' + heading(item['title']) + '}')
            compact_question = kind == 'exercise' and (len(latex) < 1600 or figure_choices) and 'longtable' not in latex
            if compact_question:
                out.append(r'\par\noindent\begin{minipage}{\linewidth}')
            out.append((r'\qitem{' + str(index) + '} ' if kind == 'exercise' else '') + latex)
            if tikz:
                out.append(r'\begin{center}' + '\n' + tikz + '\n' + r'\end{center}')
            if missing:
                out.append(r'\par\textbf{【本条插图待重绘，尚不能用于正式教案】}')
            if compact_question:
                out.append(r'\end{minipage}\par')
            if kind == 'exercise' and spacing:
                gap = 6 if ('证明' in latex or r'\begin{enumerate}' in latex) else (3 if item['difficulty'] == '简单' else 5)
                out.append(r'\vspace{' + str(gap) + 'cm}')
    out.append(r'\end{document}')
    return '\n\n'.join(out) + '\n'


_compile_lock = threading.Lock()


def make_diagram(tikz):
    validate_fragment(tikz)
    return r'''\documentclass[tikz,border=8pt]{standalone}
\usepackage{ctex,amsmath,amssymb,bm,tikz,pgfplots}
\xeCJKDeclareCharClass{CJK}{"2460 -> "2473}
\usetikzlibrary{calc,angles,quotes,arrows.meta,intersections,patterns,positioning,3d,decorations.pathreplacing,shapes.geometric}
\pgfplotsset{compat=1.18}
\begin{document}
''' + tikz + '\n' + r'\end{document}'


def compile_tex(tex, destination=None, *, cancel=None):
    if not XELATEX:
        raise ValueError('本机未找到 XeLaTeX，仍可导出 LaTeX 源码')
    digest = hashlib.sha256(tex.encode()).hexdigest()[:24]
    folder = destination or DATA / 'previews' / digest
    folder.mkdir(parents=True, exist_ok=True)
    pdf = folder / 'lesson.pdf'
    with cancellable_lock(_compile_lock, cancel):
        if cancel:
            cancel.check()
        if pdf.exists() and (folder / 'complete.json').exists():
            return folder
        (folder / 'lesson.tex').write_text(tex, encoding='utf-8')
        env = dict(os.environ, openin_any='p', openout_any='p')
        for _ in range(2):
            try:
                result = run_process([XELATEX, '-no-shell-escape', '-interaction=nonstopmode', '-halt-on-error', 'lesson.tex'],
                                        cwd=folder, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                        timeout=75, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), cancel=cancel)
            except subprocess.TimeoutExpired as error:
                raise ValueError('LaTeX 编译超时，请检查图形或公式；源码仍保留在本地') from error
            if result.returncode:
                log = result.stdout.decode('utf-8', errors='replace')
                excerpt = log[log.find('!'):][:1600] if '!' in log else log[-1600:]
                raise ValueError('LaTeX 编译未通过，请校对源码：\n' + excerpt)
        import pymupdf
        with pymupdf.open(pdf) as document:
            for n, page in enumerate(document):
                if cancel:
                    cancel.check()
                page.get_pixmap(matrix=pymupdf.Matrix(1.5, 1.5), alpha=False).save(folder / f'page-{n+1}.png')
            (folder / 'complete.json').write_text(json.dumps({'pages': len(document)}), encoding='utf-8')
    return folder
