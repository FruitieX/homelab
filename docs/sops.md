# Overwriting SOPS encrypted secrets in the configuration

The repository contains a number of secrets that have been encrypted to my age key with SOPS. You (and your cluster) won't be able to read these encrypted values, and attempting to deploy them as such will probably fail.

Thankfully you can still open these yaml files containing the secrets, and see what keys (as in key/value pair) they contain.
Search for `sops:` to find remaining encrypted secrets.

## The procedure for each secrets file is as follows:

- Open up the secrets file in your text editor and remove the entire `sops:` section at the end.

- Replace all values under `stringData` with their plain-text representations. If you're not sure what the values refer to, search for them in the repo. Remove any secrets that you don't think you will need.

- Re-encrypt the file to your age key (the recipient in `.sops.yaml`) by running: `sops --encrypt --in-place path/to/secrets-file.yaml`

- Next time you can edit the file using `sops path/to/secrets-file.yaml`

## Why post-quantum, and what to keep in mind

This repository is public, so anyone can keep a copy of the encrypted files and attack them later. They are encrypted to a hybrid ML-KEM-768 + X25519 age key (`age1pq...`).

- Never add a classical recipient (PGP or plain `age1...`): the file is only as strong as its weakest recipient.
- Files before December 2026 were encrypted to an RSA-4096 GPG key and remain in the history. Treat any value that has not changed since then as exposed if RSA falls.
- To change recipients, use `sops rotate -i --add-age <new> --rm-age <old> <file>`. `sops updatekeys` keeps the old data key, which is already public in wrapped form.
