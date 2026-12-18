-- Extensões ficam sozinhas num arquivo: no Heroku Postgres o CREATE EXTENSION passa por uma validação que
-- relê o texto do comando inteiro e quebra com barras invertidas de outras instruções (ex.: regex '^\+').
CREATE EXTENSION IF NOT EXISTS btree_gist;
