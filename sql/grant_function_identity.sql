/*
    Let the Function App's system-assigned managed identity read and write the
    application database. The identity has the same name as the Function App.

    Run it as the server's Microsoft Entra admin, connected to the application
    database (not master). Any of these works:

      sqlcmd (go-sqlcmd), with the variable set on the command line:
        sqlcmd -S <server>.database.windows.net -d <database> \
               --authentication-method ActiveDirectoryDefault \
               -v FunctionAppName=<function-app-name> -i sql/grant_function_identity.sql

      the project loader, which fills in the name:
        python data/load_sql.py --server <server>.database.windows.net --database <database> \
               --grant-identity <function-app-name>

      the portal query editor: replace the variable on the DECLARE line by hand first.
*/

SET NOCOUNT ON;

DECLARE @identity sysname = N'$(FunctionAppName)';

IF @identity = N'' OR LEFT(@identity, 2) = N'$' + N'('
    THROW 50000, N'Set FunctionAppName to the Function App name before running this script.', 1;

IF NOT EXISTS (SELECT 1 FROM sys.database_principals WHERE name = @identity)
BEGIN
    DECLARE @create nvarchar(400) = N'CREATE USER ' + QUOTENAME(@identity) + N' FROM EXTERNAL PROVIDER;';
    EXEC sys.sp_executesql @create;
END;

-- Adding a member that is already in the role is not an error, so this is safe to rerun.
DECLARE @grant nvarchar(800) =
    N'ALTER ROLE db_datareader ADD MEMBER ' + QUOTENAME(@identity) + N'; ' +
    N'ALTER ROLE db_datawriter ADD MEMBER ' + QUOTENAME(@identity) + N';';
EXEC sys.sp_executesql @grant;

SELECT member.name AS principal_name, member.type_desc, role.name AS role_name
FROM sys.database_role_members AS rm
JOIN sys.database_principals AS role ON role.principal_id = rm.role_principal_id
JOIN sys.database_principals AS member ON member.principal_id = rm.member_principal_id
WHERE member.name = @identity
ORDER BY role.name;
