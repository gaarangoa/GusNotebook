"""Exercise storage policy and S3 calls without AWS credentials or external requests."""

from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from botocore.exceptions import ClientError
from botocore.response import StreamingBody

from gusnotebook.app import close_app, create_app


NOW = datetime.now(timezone.utc)
URI = 's3://research-data/cohort'


def failure(status):
    return ClientError({'Error': {'Code': str(status), 'Message': 'sensitive server response'},
                        'ResponseMetadata': {'HTTPStatusCode': status}}, 'S3')


def body(data):
    return {'ContentLength':len(data), 'Body':StreamingBody(io.BytesIO(data), len(data))}


class CatalogS3Tests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.app = create_app(dict(STATE_DIR=self.root / 'state', WORK_DIR=self.root, AUTH_TOKEN='test',
                                   START_WATCHERS=False, TESTING=True))
        self.addCleanup(close_app, self.app)
        self.state = self.app.extensions['gusnotebook']
        self.session = self.state.store.current()
        self.http = self.app.test_client()
        self.http.environ_base.update(HTTP_AUTHORIZATION='Bearer test', HTTP_X_SESSION_ID=self.session.id)
        sdk = patch('boto3.Session')
        self.session_class = sdk.start()
        self.addCleanup(sdk.stop)
        self.aws = self.session_class.return_value.client.return_value
        self.aws.list_objects_v2.return_value = {'Contents':[]}
        self.aws.head_object.return_value = dict(LastModified=NOW, ETag='"etag"', ContentLength=5)
        self.local = self.root / 'local'
        self.local.mkdir()

    def post(self, route, **data):
        return self.http.post('/api/data/' + route, json=data, headers={'X-Client-Id':'browser'})

    def add(self, **settings):
        result = self.post('sources', action='add', kind='s3', path=URI, **settings)
        self.assertEqual(result.status_code, 200, result.json)
        return result.json['id']

    def folder(self):
        return self.post('sources', action='add', path=str(self.local), writable=True).json['id']

    def test_browser_only_connection_checks_and_validation(self):
        self.assertEqual(self.http.get('/api/data/profiles').status_code, 403)
        self.assertEqual(self.http.post('/api/data/check', json={'path':URI}).status_code, 403)
        for endpoint in ['file:///tmp', 'https://key:secret@storage.test', 'http://example.test',
                         'https://example.test/?token=key', 'https://example.test/more']:
            self.assertEqual(self.post('check', path=URI, profile='dev', endpoint=endpoint).status_code, 400)
        self.assertEqual(self.post('check', path=URI, endpoint='https://storage.test').status_code, 400)
        for value in ['s3://', 'gs://test', 's3://abc/../secrets', 's3://abc?key=123', 's3://abc/a//b']:
            self.assertEqual(self.post('check', path=value).status_code, 400)
        self.session_class.assert_not_called()
        self.assertEqual(self.post('check', path=URI, profile='research', region='us-east-2').status_code, 200)
        self.session_class.assert_called_once_with(profile_name='research')
        self.aws.list_objects_v2.assert_called_once_with(Bucket='research-data', Prefix='cohort/',
                                                        Delimiter='/', MaxKeys=1)
        self.aws.put_object.assert_not_called()
        self.aws.list_objects_v2.side_effect = failure(403)
        failed = self.post('sources', action='add', kind='s3', path=URI)
        self.assertEqual(failed.status_code, 400)
        self.assertIn('denied', failed.json['error'])
        self.assertNotIn('sensitive', failed.json['error'])
        self.assertEqual(self.state.data_catalog.sources(), [])

    def test_listing_boundaries_pagination_and_read_only(self):
        key = self.add()
        self.assertFalse(self.state.data_catalog.sources()[0]['writable'])
        self.aws.list_objects_v2.return_value = dict(
            Contents=[dict(Key=k, Size=5, LastModified=NOW) for k in (
                'cohort/data/one', 'outside/two', 'cohort/data/.private', 'cohort/data/../two', 'cohort/data/')],
            CommonPrefixes=[dict(Prefix='cohort/data/raw/')], NextContinuationToken='next+page')
        listing = self.http.get('/api/data/list', query_string={'path':URI+'/data', 'cursor':'page-one'}).json
        self.assertEqual([i['path'] for i in listing['items']], ['data/raw','data/one'])
        self.assertEqual(listing['cursor'], 'next+page')
        self.aws.list_objects_v2.assert_called_with(Bucket='research-data', Prefix='cohort/data/',
                                                   Delimiter='/', MaxKeys=250, ContinuationToken='page-one')
        self.aws.get_object.assert_not_called()
        for value in [URI+'-other/a', URI+'/../a', URI+'//outside', 's3://other/cohort/a']:
            self.assertEqual(self.http.get('/api/data/info', query_string={'path':value}).status_code, 400)
        self.aws.head_object.assert_not_called()
        local = self.folder()
        (self.local/'result.csv').write_text('data')
        response = self.post('transfer', source=local, path='result.csv', destination=key)
        self.assertEqual(response.status_code, 400)
        self.aws.put_object.assert_not_called()
        self.assertEqual(self.post('sources', action='remove', id=key).status_code, 200)
        self.aws.delete_object.assert_not_called()

    def test_upload_requires_opt_in_and_atomic_create(self):
        local = self.folder()
        key = self.add(writable=True)
        self.assertTrue(self.state.data_catalog.sources()[0]['default'])
        (self.local/'summary.csv').write_bytes(b'summary')
        (self.local/'alias.csv').symlink_to(self.local/'summary.csv')
        params = dict(source=local, destination=key, path='summary.csv', filename='processed/summary.csv')
        self.assertEqual(self.http.post('/api/data/transfer', json=params).status_code, 400)
        self.assertEqual(self.post('transfer', **dict(params, path='alias.csv')).status_code, 400)
        self.assertEqual(self.post('transfer', **dict(params, filename='../outside.csv')).status_code, 400)
        self.aws.put_object.assert_not_called()
        self.aws.put_object.side_effect = failure(412)
        response = self.post('transfer', **params)
        self.assertEqual(response.status_code, 400)
        self.assertIn('already exists', response.json['error'])
        self.assertEqual(self.aws.put_object.call_count, 1)
        self.assertEqual(self.aws.put_object.call_args.kwargs['IfNoneMatch'], '*')
        self.assertEqual(self.aws.put_object.call_args.kwargs['Key'], 'cohort/processed/summary.csv')

    def test_streamed_download_cleanup_and_no_escape(self):
        key, local = self.add(), self.folder()
        (self.local/'link').symlink_to(self.root, target_is_directory=True)
        params = dict(source=key, path='file.txt', destination=local, filename='raw/file.txt')
        for filename in ('link/out.txt', '../out.txt', '/out.txt'):
            self.assertEqual(self.post('transfer', **dict(params, filename=filename)).status_code, 400)
        self.assertEqual(self.post('transfer', **dict(params, etag='old')).status_code, 400)
        self.aws.get_object.assert_not_called()
        self.aws.get_object.return_value = dict(ContentLength=5, Body=StreamingBody(io.BytesIO(b'abc'), 5))
        self.assertEqual(self.post('transfer', **params).status_code, 400)
        target = self.local / 'raw/file.txt'
        self.assertFalse(target.exists())
        self.aws.get_object.return_value = body(b'hello')
        self.assertEqual(self.post('transfer', **params).status_code, 200)
        self.assertEqual(target.read_bytes(), b'hello')
        self.assertEqual(self.aws.get_object.call_args.kwargs['IfMatch'], '"etag"')
        self.assertEqual(self.post('transfer', **params).status_code, 400)
        self.assertEqual(self.aws.get_object.call_count, 2)

    def test_cloud_mcp_receipt_is_scoped_and_loader_checks_bytes(self):
        key = self.add(writable=True, default=True)
        history = self.state.connectors.history
        history.record(self.session, dict(name='demo', url='https://demo.test/'), dict(snapshots=True), 'pi',
                       {'id':1, 'params':dict(name='study', arguments={'studyId':'test-study'})},
                       {'id':1, 'result': {'data':[10,20]}})
        event = next(history.recent(self.session))
        self.aws.put_object.return_value = dict(ETag='"etag"', VersionId='v1')
        saved = self.post('save', source=key, retrieval=event['id'], path='raw/study.json')
        self.assertEqual(saved.json['absolute'], URI + '/raw/study.json')
        blob = self.aws.put_object.call_args.kwargs['Body'].getvalue()
        self.assertEqual(hashlib.sha256(blob).hexdigest(), event['sha256'])
        self.aws.head_object.return_value.update(ContentLength=len(blob), VersionId='v1')
        params = dict(source=key, path='raw/study.json')
        info = self.http.get('/api/data/info', query_string=params).json
        self.assertEqual(info['retrieval']['dataset'], 'test-study')
        cell = self.post('insert', **params).json
        code = self.state.notebooks.get(cell['notebook']).cell_json(cell['id'])['source']
        self.aws.get_object.return_value = body(blob)
        scope = {}
        exec(code, scope)
        self.assertEqual(scope[cell['variable']], json.loads(blob))
        self.aws.get_object.return_value = body(b'{}')
        with self.assertRaisesRegex(ValueError, 'changed'):
            exec(code, scope)
        self.aws.head_object.return_value.update(VersionId='v2')
        self.assertNotIn('retrieval', self.http.get('/api/data/info', query_string=params).json)

    def test_metadata_reads_are_bounded_and_search_stops(self):
        key = self.add()
        self.aws.head_object.return_value.update(ContentLength=1024**4)
        prefix = b'id,count\n' + b'x'*(65536-9)
        self.aws.get_object.return_value = dict(body(prefix), ContentRange='bytes 0-65535/1099511627776')
        info = self.http.get('/api/data/info', query_string=dict(source=key,path='data.csv')).json
        self.assertEqual(info['column_count'], 2)
        self.assertEqual(self.aws.get_object.call_args.kwargs['Range'], 'bytes=0-65535')
        self.aws.list_objects_v2.reset_mock()
        self.aws.list_objects_v2.return_value = dict(NextContinuationToken='more')
        result = self.http.get('/api/data/list?q=unknown').json
        self.assertTrue(result['truncated'])
        self.assertEqual(self.aws.list_objects_v2.call_count, 5)
        self.assertEqual(self.aws.get_object.call_count, 1)
