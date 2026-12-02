"""Gera os slides PDF da AV2 a partir das evidências versionadas."""
import json
from pathlib import Path
from reportlab.pdfgen import canvas
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.lib.colors import HexColor

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).with_name('apresentacao-parte-2-g04.pdf')
FONT_DIR = Path('/System/Library/Fonts/Supplemental')
W, H = 960, 540
INK, MUTED, ORANGE, LIGHT = map(HexColor, ['#202020', '#595959', '#E85C0D', '#EEEEEE'])


def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--font-dir', type=Path, default=FONT_DIR,
                        help='Pasta com Arial.ttf e Arial Bold.ttf')
    args = parser.parse_args()
    for name, file in [('Arial', 'Arial.ttf'), ('Arial-Bold', 'Arial Bold.ttf')]:
        pdfmetrics.registerFont(TTFont(name, str(args.font_dir / file)))
    metrics = json.loads((ROOT / 'evidencias/metricas-parquet-local.json').read_text())
    costs = json.loads((ROOT / 'evidencias/custos-av2.json').read_text())
    accesses = json.loads((ROOT / 'evidencias/acesso-camadas.json').read_text())
    c = canvas.Canvas(str(OUT), pagesize=(W, H), invariant=True)
    c.setTitle('Crime Brasil - AV2 - Grupo g04')
    c.setAuthor('Grupo g04 - CESAR School')

    def text(x, y, value, size=20, bold=False, color=INK):
        c.setFillColor(color)
        c.setFont('Arial-Bold' if bold else 'Arial', size)
        if pdfmetrics.stringWidth(value, 'Arial-Bold' if bold else 'Arial', size) > W - x - 46:
            raise ValueError(f'Texto excede a largura do slide: {value}')
        c.drawString(x, y, value)

    def slide(number, title, subtitle, source):
        c.setFillColor(HexColor('#FFFFFF')); c.rect(0, 0, W, H, fill=1, stroke=0)
        text(48, 486, title, 31, True)
        if subtitle: text(48, 451, subtitle, 18, color=MUTED)
        c.setStrokeColor(LIGHT); c.line(48, 43, 912, 43)
        text(48, 24, source, 9, color=MUTED)
        text(887, 24, f'{number}/7', 10, color=MUTED)

    def bullet(y, title, detail=None):
        c.setFillColor(ORANGE); c.rect(49, y + 3, 7, 7, fill=1, stroke=0)
        text(70, y, title, 21, True)
        if detail: text(70, y - 30, detail, 18, color=MUTED)

    def table(headers, rows, widths, y=375, height=53):
        xs = [48]
        for width in widths: xs.append(xs[-1] + width)
        for j, value in enumerate(headers): text(xs[j] + 8, y, value, 17, True)
        c.setStrokeColor(ORANGE); c.line(48, y - 14, xs[-1], y - 14)
        for i, row in enumerate(rows):
            yy = y - (i + 1) * height
            for j, value in enumerate(row):
                value = str(value)
                if j > 0 and value[:1].isdigit():
                    c.setFillColor(INK); c.setFont('Arial', 20)
                    c.drawRightString(xs[j + 1] - 12, yy, value)
                else:
                    text(xs[j] + 8, yy, value, 20)
            c.setStrokeColor(LIGHT); c.line(48, yy - 18, xs[-1], yy - 18)

    slide(1, 'Crime Brasil', 'Data Lake na AWS para análise de homicídio doloso',
          'CESAR School - Engenharia de Dados 2026.2 - Grupo g04')
    text(48, 325, 'Uma plataforma, três camadas', 37, True)
    text(48, 270, 'BancoVDE, Terraform, Glue, Athena e Lake Formation', 23)
    text(48, 175, 'AV2', 24, True, ORANGE)
    text(48, 135, 'Resultados de 27/11/2026 e revisão de conformidade de 01/12/2026', 17, color=MUTED)
    c.showPage()

    slide(2, 'Vítimas por UF e ano', 'Homicídio doloso na abrangência Estadual do BancoVDE',
          'Fonte: BancoVDE e referência local do grupo, edição verificada em 27/11/2026')
    table(['Ano', 'Registros da fonte', 'Vítimas no recorte'],
          [(f"{m['ano']}{' (parcial)' if m['ano'] == 2026 else ''}", f"{m['linhas_raw']:,}".replace(',', '.'),
            f"{m['vitimas']:,}".replace(',', '.')) for m in metrics], [260, 295, 305])
    text(48, 116, '2026 cobre somente o período disponível na fonte.', 21, True)
    text(48, 83, 'O indicador de meses informados acompanha cada resultado por UF.', 18, color=MUTED)
    c.showPage()

    slide(3, 'Três camadas com grãos explícitos', 'Infraestrutura em módulo Terraform, catálogo declarado sem Crawler',
          'Fonte: arquitetura e decisões de engenharia do grupo g04')
    columns = [(48, 'Raw', 'CSV anual', 'Registro recebido'),
               (350, 'Trusted', 'Parquet Snappy', 'Registro tipado'),
               (652, 'Refined', 'Parquet Snappy', 'Uma linha por UF e ano')]
    for x, title, fmt, grain in columns:
        text(x, 365, title, 28, True, ORANGE)
        text(x, 319, fmt, 21, True)
        text(x, 280, grain, 18)
        text(x, 242, 'Partição: ano', 18, color=MUTED)
    c.setStrokeColor(INK)
    for x in [285, 587]:
        c.line(x, 332, x + 35, 332); c.line(x + 35, 332, x + 28, 338); c.line(x + 35, 332, x + 28, 326)
    bullet(160, '2.290.260 registros preservados', 'Repetições da fonte permanecem até existir uma chave de negócio válida.')
    c.showPage()

    slide(4, 'Parquet mantém a consulta abaixo da meta', 'Meta anual na refined: até 1.048.576 bytes lidos',
          'Fonte: consultas Athena e métricas locais do grupo, execução de 27/11/2026')
    table(['Ano', 'Bytes lidos', 'Custo estimado (US$)'],
          [(item['ano'], item['bytes_lidos'], item['custo_estimado_usd']) for item in costs], [260, 295, 305])
    text(48, 116, 'Mínimo faturável: 10 MiB por consulta sob demanda.', 21, True)
    text(48, 83, 'Estimativa com tarifa de referência de US$ 5/TB. Valores não são uma fatura.', 18, color=MUTED)
    c.showPage()

    slide(5, 'Reexecução e backfill preservam os resultados', 'Substituição determinística somente dos anos solicitados',
          'Fonte: dois jobs completos, job 2024 e snapshots do grupo, 27/11/2026')
    bullet(364, 'Primeira execução e repetição completa', 'Mesmas contagens na trusted e os mesmos 81 resultados na refined.')
    bullet(258, 'Backfill isolado de 2024', '2025 e 2026 conservaram o conteúdo e os horários dos objetos.')
    bullet(152, 'Contrato CSV validado antes da gravação', 'O parser compartilhado preserva caracteres, nulos e repetições da fonte.')
    c.showPage()

    slide(6, 'Acesso separado por camada e por resultado', 'Workgroups e prefixos S3 exclusivos para administrador, analyst e manager',
          'Fonte: matriz LF, políticas revisadas e evidências de acesso do grupo g04')
    table(['Perfil', 'Raw', 'Trusted', 'Refined'],
          [('Analyst', 'Negado', 'Permitido', 'Permitido'),
           ('Manager', 'Negado', 'Negado', 'Permitido')], [260, 200, 200, 200], height=55)
    text(48, 155, 'Resultados de outro perfil também precisam receber AccessDenied.', 21, True)
    current = any(x.get('teste') == 'manager-resultado-trusted' for x in accesses)
    if current:
        text(48, 111, f'{len(accesses)} testes de acesso registrados, incluindo isolamento dos CSVs.', 19)
    else:
        text(48, 111, 'Seis testes históricos. Aceite ampliado preparado para nova execução.', 19)
    text(48, 78, 'A configuração LF altera somente os bancos e as tabelas deste projeto.', 18, color=MUTED)
    text(48, 55, '[Aceite ampliado na AWS pendente de aplicação das correções.]', 11, color=HexColor('#B12727'))
    c.showPage()

    slide(7, 'Demonstração e reprodutibilidade', 'Roteiro para uma defesa de até cinco minutos',
          'Fonte: README, verificador e roteiro de apresentação do grupo g04')
    bullet(365, 'Mostrar o aceite e as decisões com métricas', 'Consulta anual, bytes lidos, resultado e IDs de execução.')
    bullet(264, 'Mostrar reexecução e controle de acesso', 'Jobs completos, backfill 2024 e negações no catálogo e nos resultados S3.')
    bullet(163, 'Validar a limpeza após a demonstração', 'O pós-destroy confere buckets, backend, Glue, IAM e Lake Formation.')
    text(48, 77, 'A prova destrutiva exige execução na conta AWS. O código isolado não a comprova.', 16, color=MUTED)
    c.showPage()
    c.save()
    print(OUT)


if __name__ == '__main__':
    main()
