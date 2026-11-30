"""Deduplicação binária de comprovantes dentro de cada pasta de competência."""
import argparse
import filecmp
import hashlib
import os
import re
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

from compartilhado import models
from compartilhado.utils import logger


def deduplicar_mes(raiz, mes_id):
    mes = models.Meses.get_by_id(mes_id)
    pasta = (Path(raiz) / 'anexos' / str(mes.condominio_id_id) / mes.competencia.replace('-', '')).resolve()
    anexos = list(models.Anexos.select().join(models.Transacoes).join(models.Subcategorias)
                  .join(models.Categorias).where(models.Categorias.mes_id == mes_id))
    grupos = {}
    mudancas = {}
    for anexo in anexos:
        if not anexo.caminho_local:
            continue
        caminho = (Path(raiz) / anexo.caminho_local).resolve()
        if caminho.parent != pasta or not caminho.is_file():
            continue
        digest = hashlib.sha256()
        with caminho.open('rb') as arquivo:
            for bloco in iter(lambda: arquivo.read(1024 * 1024), b''):
                digest.update(bloco)
        candidatos = grupos.setdefault((caminho.suffix.casefold(), caminho.stat().st_size, digest.digest()), [])
        original = next((item for item in candidatos if filecmp.cmp(caminho, item[0], shallow=False)), None)
        if original is None:
            candidatos.append((caminho, anexo.caminho_local))
        elif caminho != original[0]:
            mudancas[anexo.caminho_local] = original[1]
    with models.db.atomic():
        for antigo, novo in mudancas.items():
            models.Anexos.update(caminho_local=novo).where(models.Anexos.caminho_local == antigo).execute()
    for caminho in dict.fromkeys(mudancas.values()):
        logger.debug('Arquivo mantido: %s', caminho)
    removidos = 0
    for antigo, novo in mudancas.items():
        if (not models.Anexos.select().where(models.Anexos.caminho_local == antigo).exists()
                and not models.PrestacoesContas.select().where(models.PrestacoesContas.caminho_local == antigo).exists()):
            (Path(raiz) / antigo).unlink(missing_ok=True)
            removidos += 1
            logger.debug('Arquivo duplicado removido: %s; referências apontam para: %s', antigo, novo)
        else:
            logger.debug('Arquivo duplicado mantido por outra referência: %s; anexos apontam para: %s', antigo, novo)
    logger.info('%s %s: %s arquivo(s) duplicado(s) removido(s).', mes.condominio_id_id, mes.competencia, removidos)
    return removidos


def competencia(valor):
    if not re.fullmatch(r'\d{4}-(0[1-9]|1[0-2])', valor):
        raise argparse.ArgumentTypeError('Use a competência no formato AAAA-MM.')
    return valor


def main():
    parser = argparse.ArgumentParser(description='Deduplica anexos por competência.')
    parser.add_argument('inicio', type=competencia)
    parser.add_argument('fim', type=competencia)
    interativo = len(sys.argv) == 1
    if interativo:
        valores = [input('Competência inicial (AAAA-MM): '), input('Competência final (AAAA-MM): ')]
    else:
        valores = None
    args = parser.parse_args(valores)
    if args.inicio > args.fim:
        parser.error('A competência inicial deve ser anterior ou igual à final.')
    banco = RAIZ / 'compartilhado' / 'database' / 'winker_data.db'
    if not banco.is_file():
        parser.error('Banco de dados não encontrado.')
    models.db.init(str(banco), pragmas={'foreign_keys': 1})
    try:
        for mes in models.Meses.select().where(models.Meses.competencia.between(args.inicio, args.fim)):
            deduplicar_mes(RAIZ, mes.id)
    finally:
        models.db.close()
    if interativo:
        input('\nPressione Enter para fechar...')


if __name__ == '__main__':
    main()
