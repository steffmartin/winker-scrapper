"""Testes de revisão com banco descartável, sem acesso ao banco da aplicação."""
import os
import tempfile
import unittest

from compartilhado import models
from bff.main import Api
from pypdf import PdfReader, PdfWriter


class RevisaoBancoIsoladoTest(unittest.TestCase):
    def setUp(self):
        self.pasta = tempfile.TemporaryDirectory()
        self.banco = os.path.join(self.pasta.name, 'revisao.db')
        models.init_models(self.banco)
        models.Condominio.create(id='teste', nome='Condomínio de teste')
        self.mes = models.Meses.create(condominio_id='teste', competencia='2025-01', exibicao='JAN/2025',
                                       consistente=0, revisado_usuario=0)
        self.api = Api(db_path=self.banco)

    def tearDown(self):
        if not models.db.is_closed():
            models.db.close()
        self.pasta.cleanup()

    def test_mes_pendente_deixa_lista_apos_revisao(self):
        antes = self.api.get_registros_nao_revisados('meses')
        self.assertEqual(antes['status'], 'success')
        self.assertEqual([r['id'] for r in antes['data']], [self.mes.id])
        atualizacao = self.api.update_registro_revisado('meses', {'id': self.mes.id, 'revisado_usuario': 1})
        self.assertEqual(atualizacao['status'], 'success')
        self.assertEqual(self.api.get_registros_nao_revisados('meses')['data'], [])
        revisados = self.api.get_registros_nao_revisados('meses', True)
        self.assertEqual([r['id'] for r in revisados['data']], [self.mes.id])

    def test_paginas_pdf_validas_e_invalidas_na_revisao(self):
        categoria = models.Categorias.create(mes_id=self.mes, tipo='D')
        sub = models.Subcategorias.create(categoria_id=categoria, tipo='D')
        transacao = models.Transacoes.create(subcategoria_id=sub, tipo='D', revisado_usuario=0)
        origem = os.path.join(self.pasta.name, 'origem.pdf')
        escritor = PdfWriter()
        for largura in (100, 200, 300, 400):
            escritor.add_blank_page(width=largura, height=100)
        with open(origem, 'wb') as arquivo:
            escritor.write(arquivo)
        self.api._raiz_projeto = self.pasta.name
        payload = {'id': transacao.id, 'revisado_usuario': 1,
                   'anexos_lista': [{'caminho_local': origem, 'paginas': '1,3-5'}]}
        self.assertEqual(self.api.update_registro_revisado('lancamentos', payload)['status'], 'error')
        self.assertEqual(models.Anexos.select().count(), 0)
        self.assertEqual(models.Transacoes.get_by_id(transacao.id).revisado_usuario, 0)
        payload['anexos_lista'][0]['paginas'] = '1,3-4'
        self.assertEqual(self.api.update_registro_revisado('lancamentos', payload)['status'], 'success')
        caminho = os.path.join(self.pasta.name, models.Anexos.get().caminho_local)
        self.assertEqual([int(p.mediabox.width) for p in PdfReader(caminho).pages], [100, 300, 400])

    def test_contagem_paginas_e_erro_de_leitura(self):
        caminho = os.path.join(self.pasta.name, 'teste.pdf')
        escritor = PdfWriter()
        for _ in range(2):
            escritor.add_blank_page(width=100, height=100)
        with open(caminho, 'wb') as arquivo:
            escritor.write(arquivo)
        self.assertEqual(self.api.contar_paginas_pdf(caminho), {'status': 'success', 'data': 2})
        with open(caminho, 'wb') as arquivo:
            arquivo.write(b'pdf invalido')
        resultado = self.api.contar_paginas_pdf(caminho)
        self.assertEqual(resultado['status'], 'error')
        self.assertIn('Não foi possível ler o PDF', resultado['message'])

    def test_remover_anexo_compartilhado_preserva_arquivo(self):
        categoria = models.Categorias.create(mes_id=self.mes)
        sub = models.Subcategorias.create(categoria_id=categoria)
        primeira = models.Transacoes.create(subcategoria_id=sub)
        segunda = models.Transacoes.create(subcategoria_id=sub)
        caminho = 'compartilhado.pdf'
        with open(os.path.join(self.pasta.name, caminho), 'wb') as arquivo:
            arquivo.write(b'comprovante')
        a = models.Anexos.create(transacao_id=primeira, caminho_local=caminho)
        models.Anexos.create(transacao_id=segunda, caminho_local=caminho)
        self.api._raiz_projeto = self.pasta.name
        resultado = self.api.update_registro_revisado('lancamentos', {'id': primeira.id, 'anexos_removidos': [a.id]})
        self.assertEqual(resultado['status'], 'success')
        self.assertTrue(os.path.exists(os.path.join(self.pasta.name, caminho)))

    def test_alterar_extensao_de_anexo_compartilhado_preserva_outro(self):
        categoria = models.Categorias.create(mes_id=self.mes)
        sub = models.Subcategorias.create(categoria_id=categoria)
        primeira = models.Transacoes.create(subcategoria_id=sub)
        segunda = models.Transacoes.create(subcategoria_id=sub)
        caminho = 'compartilhado.pdf'
        with open(os.path.join(self.pasta.name, caminho), 'wb') as arquivo:
            arquivo.write(b'comprovante')
        a = models.Anexos.create(transacao_id=primeira, caminho_local=caminho, extensao='pdf')
        b = models.Anexos.create(transacao_id=segunda, caminho_local=caminho, extensao='pdf')
        self.api._raiz_projeto = self.pasta.name
        resultado = self.api.update_registro_revisado('documentos', {'id': a.id, 'tipo_doc': 'C', 'extensao': 'txt'})
        self.assertEqual(resultado['status'], 'success')
        self.assertEqual(models.Anexos.get_by_id(b.id).caminho_local, caminho)
        novo_caminho = models.Anexos.get_by_id(a.id).caminho_local
        self.assertNotEqual(novo_caminho, caminho)
        with open(os.path.join(self.pasta.name, novo_caminho), 'rb') as arquivo:
            self.assertEqual(arquivo.read(), b'comprovante')
        self.assertTrue(os.path.exists(os.path.join(self.pasta.name, caminho)))

    def test_inicializacao_sem_banco_ou_sem_condominio_retorna_erro(self):
        ausente = Api(db_path=os.path.join(self.pasta.name, 'ausente.db'))
        self.assertEqual(ausente.init_error, 'Banco de dados não encontrado.')
        outro = os.path.join(self.pasta.name, 'vazio.db')
        models.db.close()
        models.init_models(outro)
        vazio = Api(db_path=outro)
        self.assertEqual(vazio.init_error, 'Nenhum condomínio definido ou encontrado no banco.')

    def test_inicializacao_usa_preferencia_ou_primeiro_condominio(self):
        self.assertEqual(self.api.condo_id, 'teste')
        models.Condominio.create(id='outro', nome='Outro')
        preferencia = models.PreferenciasUsuario.select().first()
        preferencia.condominio_id = 'outro'
        preferencia.save()
        outra_api = Api(db_path=self.banco)
        self.assertEqual(outra_api.condo_id, 'outro')


if __name__ == '__main__':
    unittest.main()
