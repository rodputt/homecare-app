-- Extensões ficam sozinhas num arquivo, sem nenhuma barra invertida: no Heroku Postgres o CREATE EXTENSION
-- passa por uma validação que relê o texto do comando inteiro e quebra com as barras das regex de telefone.
CREATE EXTENSION IF NOT EXISTS btree_gist;
