import os
import argparse
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from compartilhado import models
from extrator.deduplicar_anexos import deduplicar_mes, competencia
from extrator import deduplicar_anexos


class DeduplicacaoTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        models.init_models(os.path.join(self.temp.name, 'teste.db'))
        models.Condominio.create(id='1')
        self.mes = models.Meses.create(condominio_id='1', competencia='2025-01')
        categoria = models.Categorias.create(mes_id=self.mes)
        sub = models.Subcategorias.create(categoria_id=categoria)
        self.transacao = models.Transacoes.create(subcategoria_id=sub)
        self.pasta = Path(self.temp.name) / 'anexos' / '1' / '202501'
        self.pasta.mkdir(parents=True)

    def tearDown(self):
        models.db.close()
        self.temp.cleanup()

    def anexo(self, nome, conteudo):
        (self.pasta / nome).write_bytes(conteudo)
        return models.Anexos.create(transacao_id=self.transacao, caminho_local=f'anexos/1/202501/{nome}')

    def test_deduplica_por_conteudo_e_preserva_referencias(self):
        a = self.anexo('a.pdf', b'igual')
        b = self.anexo('b.pdf', b'igual')
        c = self.anexo('c.pdf', b'outro')
        self.assertEqual(deduplicar_mes(self.temp.name, self.mes.id), 1)
        self.assertEqual(models.Anexos.get_by_id(b.id).caminho_local, a.caminho_local)
        self.assertFalse((self.pasta / 'b.pdf').exists())
        self.assertTrue((self.pasta / 'c.pdf').exists())
        self.assertEqual(deduplicar_mes(self.temp.name, self.mes.id), 0)

    def test_deduplica_extensoes_iguais_sem_distinguir_maiusculas(self):
        primeiro = self.anexo('primeiro.PDF', b'mesmo conteudo')
        segundo = self.anexo('segundo.pdf', b'mesmo conteudo')
        diferente = self.anexo('terceiro.bin', b'mesmo conteudo')
        self.assertEqual(deduplicar_mes(self.temp.name, self.mes.id), 1)
        self.assertEqual(models.Anexos.get_by_id(segundo.id).caminho_local, primeiro.caminho_local)
        self.assertEqual(models.Anexos.get_by_id(diferente.id).caminho_local, diferente.caminho_local)
        self.assertTrue((self.pasta / 'primeiro.PDF').is_file())
        self.assertFalse((self.pasta / 'segundo.pdf').exists())
        self.assertTrue((self.pasta / 'terceiro.bin').is_file())
        self.assertEqual(deduplicar_mes(self.temp.name, self.mes.id), 0)

    def test_log_debug_identifica_arquivos_e_destino(self):
        self.anexo('mantido.pdf', b'igual')
        self.anexo('duplicado.pdf', b'igual')
        self.anexo('unico.pdf', b'diferente')
        with self.assertLogs('winker', level='DEBUG') as registros:
            self.assertEqual(deduplicar_mes(self.temp.name, self.mes.id), 1)
        mensagens = '\n'.join(registros.output)
        self.assertIn('Arquivo mantido: anexos/1/202501/mantido.pdf', mensagens)
        self.assertNotIn('unico.pdf', mensagens)
        self.assertIn('Arquivo duplicado removido: anexos/1/202501/duplicado.pdf; referências apontam para: anexos/1/202501/mantido.pdf', mensagens)
        self.assertIn('1 arquivo(s) duplicado(s) removido(s)', mensagens)
        with self.assertLogs('winker', level='DEBUG') as registros:
            self.assertEqual(deduplicar_mes(self.temp.name, self.mes.id), 0)
        self.assertFalse(any('Arquivo mantido:' in mensagem for mensagem in registros.output))

    def test_log_debug_registra_duplicado_retido_por_prestacao(self):
        self.anexo('mantido.pdf', b'igual')
        duplicado = self.anexo('duplicado.pdf', b'igual')
        models.PrestacoesContas.create(mes_id=self.mes, caminho_local=duplicado.caminho_local)
        with self.assertLogs('winker', level='DEBUG') as registros:
            self.assertEqual(deduplicar_mes(self.temp.name, self.mes.id), 0)
        self.assertIn('Arquivo duplicado mantido por outra referência: anexos/1/202501/duplicado.pdf', '\n'.join(registros.output))
        self.assertTrue((self.pasta / 'duplicado.pdf').exists())

    def test_mesmo_conteudo_em_transacoes_e_competencias_distintas(self):
        primeiro = self.anexo('primeiro.pdf', b'mesmo documento')
        segunda_transacao = models.Transacoes.create(subcategoria_id=self.transacao.subcategoria_id)
        (self.pasta / 'segundo.pdf').write_bytes(b'mesmo documento')
        segundo = models.Anexos.create(transacao_id=segunda_transacao, caminho_local='anexos/1/202501/segundo.pdf')
        outro_mes = models.Meses.create(condominio_id='1', competencia='2025-02')
        outra_categoria = models.Categorias.create(mes_id=outro_mes)
        outra_sub = models.Subcategorias.create(categoria_id=outra_categoria)
        outra_transacao = models.Transacoes.create(subcategoria_id=outra_sub)
        outra_pasta = self.pasta.parent / '202502'
        outra_pasta.mkdir()
        (outra_pasta / 'terceiro.pdf').write_bytes(b'mesmo documento')
        terceiro = models.Anexos.create(transacao_id=outra_transacao, caminho_local='anexos/1/202502/terceiro.pdf')

        self.assertEqual(deduplicar_mes(self.temp.name, self.mes.id), 1)
        self.assertEqual(models.Anexos.get_by_id(segundo.id).caminho_local, primeiro.caminho_local)
        self.assertEqual(models.Anexos.get_by_id(terceiro.id).caminho_local, 'anexos/1/202502/terceiro.pdf')
        self.assertTrue((outra_pasta / 'terceiro.pdf').exists())

    def test_valida_competencia(self):
        self.assertEqual(competencia('2025-01'), '2025-01')
        with self.assertRaises(argparse.ArgumentTypeError):
            competencia('2025-13')

    def test_ignora_caminhos_ausentes_e_fora_da_pasta(self):
        models.Anexos.create(transacao_id=self.transacao, caminho_local=None)
        models.Anexos.create(transacao_id=self.transacao, caminho_local='ausente.pdf')
        models.Anexos.create(transacao_id=self.transacao, caminho_local='anexos/1/202501/ausente.pdf')
        self.assertEqual(deduplicar_mes(self.temp.name, self.mes.id), 0)

    def test_cli_valida_intervalo_e_banco_e_executa(self):
        raiz = Path(self.temp.name)
        with patch.object(deduplicar_anexos, 'RAIZ', raiz):
            with patch('sys.argv', ['deduplicar', '2025-12', '2025-01']), self.assertRaises(SystemExit):
                deduplicar_anexos.main()
            with patch('sys.argv', ['deduplicar', '2025-01', '2025-12']), self.assertRaises(SystemExit):
                deduplicar_anexos.main()
            pasta_banco = raiz / 'compartilhado' / 'database'
            pasta_banco.mkdir(parents=True)
            models.db.close()
            os.replace(raiz / 'teste.db', pasta_banco / 'winker_data.db')
            with patch('sys.argv', ['deduplicar', '2025-01', '2025-12']):
                deduplicar_anexos.main()

    def test_atalho_solicita_intervalo_interativamente(self):
        raiz = Path(self.temp.name)
        pasta_banco = raiz / 'compartilhado' / 'database'
        pasta_banco.mkdir(parents=True)
        models.db.close()
        os.replace(raiz / 'teste.db', pasta_banco / 'winker_data.db')
        with (patch.object(deduplicar_anexos, 'RAIZ', raiz),
              patch('sys.argv', ['deduplicar']),
              patch('builtins.input', side_effect=['2025-01', '2025-12', '']) as entrada):
            deduplicar_anexos.main()
        self.assertEqual(entrada.call_count, 3)
